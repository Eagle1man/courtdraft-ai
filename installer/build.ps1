[CmdletBinding()]
param(
    [string]$Version = "1.1.0",
    [switch]$SkipPortableZip,
    [string]$Wheelhouse = "",
    # Осознанная сборка без корпуса: пропустить отсутствие corpus/*.jsonl.
    # По умолчанию отсутствие корпуса — ошибка, чтобы поставка не вышла без проверки норм/практики.
    [switch]$AllowMissingCorpus
)

$ErrorActionPreference = "Stop"
$installer = $PSScriptRoot
$root = Split-Path -Parent $installer
$stage = Join-Path $installer "stage"
$dist = Join-Path $installer "dist"
$runtime = Join-Path $stage "runtime\python"
$site = Join-Path $runtime "Lib\site-packages"

function Find-Iscc {
    # Inno Setup ставится куда угодно: ищем по реестру, потом по типовым путям.
    $roots = @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*"
    )
    foreach ($entry in (Get-ItemProperty $roots -ErrorAction SilentlyContinue |
            Where-Object { $_.DisplayName -like "Inno Setup*" -and $_.InstallLocation })) {
        $candidate = Join-Path $entry.InstallLocation "ISCC.exe"
        if (Test-Path $candidate) { return $candidate }
    }
    $candidates = @(
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe",
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        "D:\tools\InnoSetup6\ISCC.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }
    $cmd = Get-Command iscc.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

Write-Host "== Помощник в суде: сборка установочного комплекта ==" -ForegroundColor Cyan
Write-Host "Repo: $root"
Write-Host "Version: $Version"

# 1. Python 3.12 обязателен: на 3.14 колёса несовместимы с embeddable 3.12.
$py312 = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
if (-not $py312) {
    throw "Нет Python 3.12. Установите Python 3.12 x64 и повторите."
}
Write-Host "Python 3.12: $py312"

# 2. Чистим только сгенерированный stage.
if (Test-Path $stage) {
    # Процесс, запущенный из stage (например, после проверки поставки),
    # держит .pyd и не даёт удалить каталог.
    Get-Process -ErrorAction SilentlyContinue | Where-Object {
        try { $_.Path -and $_.Path.StartsWith($stage, 'OrdinalIgnoreCase') } catch { $false }
    } | ForEach-Object {
        Write-Warning "Снимаю процесс из stage: $($_.Id) $($_.ProcessName)"
        Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 1

    $removed = $false
    for ($attempt = 1; $attempt -le 3 -and -not $removed; $attempt++) {
        try {
            Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction Stop
            $removed = $true
        } catch {
            if ($attempt -eq 3) { throw "Не удалось очистить stage: $($_.Exception.Message)" }
            Write-Warning "stage занят (попытка $attempt), повторяю..."
            Start-Sleep -Seconds 2
        }
    }
}
New-Item -ItemType Directory -Force $stage, $dist, $runtime, $site | Out-Null

# 3. Разворачиваем embeddable Python.
$embedZip = Join-Path $installer "vendor\python-3.12.10-embed-amd64.zip"
if (-not (Test-Path $embedZip)) {
    throw "Нет $embedZip. Скачайте python-3.12.10-embed-amd64.zip с python.org."
}
Expand-Archive -LiteralPath $embedZip -DestinationPath $runtime -Force

# 3.1. Embeddable Python изолирован: при наличии ._pth он игнорирует PYTHONPATH
# и не видит site-packages. Без этой записи приложение не импортируется вообще.
$pth = Join-Path $runtime "python312._pth"
@(
    "python312.zip",
    ".",
    "Lib\site-packages",
    "..\..\backend"
) | Set-Content -LiteralPath $pth -Encoding ascii

# 4. Ставим зависимости в site-packages runtime, не в системный Python.
$buildVenv = Join-Path $installer ".build-venv"
$buildPython = Join-Path $buildVenv "Scripts\python.exe"
# Venv мог остаться недоделанным после прерванной сборки: без pip он бесполезен.
$venvPip = Join-Path $buildVenv "Lib\site-packages\pip\__init__.py"
if ((Test-Path $buildPython) -and -not (Test-Path $venvPip)) {
    Write-Warning "В .build-venv нет pip — пересоздаю окружение."
    Remove-Item -LiteralPath $buildVenv -Recurse -Force
}
if (-not (Test-Path $buildPython)) {
    & py -3.12 -m venv $buildVenv
}
# WMI на этой машине не отвечает: platform.system() висит, и pip встаёт намертво.
# sitecustomize из build-tools уводит platform() на резервный путь без WMI.
$env:PYTHONPATH = (Join-Path $installer "build-tools")
$pipLog = Join-Path $installer "build-pip.log"
# Локальный wheelhouse (колёса Windows, скачанные на ВМ) позволяет собрать
# поставку без сети и без разбора индекса PyPI (на 8 ГБ это давало MemoryError).
$wheelhouseDir = ""
if ($Wheelhouse) {
    $wheelhouseDir = $Wheelhouse
} elseif (Test-Path (Join-Path $installer "wheelhouse-win")) {
    $wheelhouseDir = Join-Path $installer "wheelhouse-win"
}
if ($wheelhouseDir) {
    if (-not (Test-Path -LiteralPath $wheelhouseDir)) {
        Write-Warning "Wheelhouse не найден: $wheelhouseDir — перехожу на онлайн-установку."
        $wheelhouseDir = ""
    } else {
        $wheelhouseDir = (Resolve-Path -LiteralPath $wheelhouseDir -ErrorAction Stop).Path
        $whFiles = @(Get-ChildItem -LiteralPath $wheelhouseDir -File -ErrorAction SilentlyContinue)
        if (-not $whFiles) {
            Write-Warning "Wheelhouse указан, но пуст: $wheelhouseDir — перехожу на онлайн-установку."
            $wheelhouseDir = ""
        } else {
            Write-Host "Wheelhouse: $wheelhouseDir ($($whFiles.Count) файлов)"
        }
    }
} else {
    Write-Host "Wheelhouse: не задан (онлайн-установка зависимостей)"
}
try {
    # pip в .build-venv уже есть; self-upgrade здесь не обязателен и на Windows
    # иногда зависает, поэтому обновляем только если pip отсутствует/сломался.
    # При ошибке/предупреждении в stderr PowerShell 5.1 может бросить NativeCommandError при Stop.
    $prevEapPip = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $pipVersion = (& $buildPython -m pip --version 2>&1 | ForEach-Object { "$_" }) -join "`n"
        $pipCheckExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEapPip
    }
    if ($pipCheckExit -ne 0) {
        throw "pip в .build-venv не работает: $pipVersion"
    }
    Write-Host "pip: $pipVersion"
    # Вывод пишем в лог: тихий pip скрывает зависание, а полный вывод в консоль
    # неудобно разбирать после отмены. Лог оставляем рядом со stage.
    # Один проход по requirements-runtime.txt (построчный запуск pip
    # переустанавливал общие зависимости и выдавал предупреждения в stderr,
    # которые PowerShell с ErrorActionPreference=Stop принимал за ошибку).
    if (Test-Path $pipLog) { Remove-Item -LiteralPath $pipLog -Force }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if ($wheelhouseDir) {
            Write-Host "pip install: requirements-runtime.txt (offline, wheelhouse=$wheelhouseDir)"
            & $buildPython -m pip install --no-index --find-links $wheelhouseDir --target $site --no-compile `
                --disable-pip-version-check --no-input --progress-bar off `
                -r (Join-Path $installer "requirements-runtime.txt") *>&1 |
                Tee-Object -FilePath $pipLog
        } else {
            Write-Host "pip install: requirements-runtime.txt"
            & $buildPython -m pip install --target $site --no-compile `
                --disable-pip-version-check --no-input --progress-bar off `
                -r (Join-Path $installer "requirements-runtime.txt") *>&1 |
                Tee-Object -FilePath $pipLog
        }
        $pipExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($pipExit -ne 0) {
        throw "pip install завершился с кодом $pipExit (лог: $pipLog)"
    }
} finally {
    Remove-Item Env:\PYTHONPATH -ErrorAction SilentlyContinue
}

# 5. Копируем приложение и статические файлы. Кэш байткода не нужен и
# опасен: .pyc от другой версии Python ломает запуск.
$backend = Join-Path $root "backend"
$stageBackend = Join-Path $stage "backend"
New-Item -ItemType Directory -Force $stageBackend | Out-Null
Copy-Item -LiteralPath (Join-Path $backend "app") -Destination $stageBackend -Recurse
Copy-Item -LiteralPath (Join-Path $backend "alembic") -Destination $stageBackend -Recurse -ErrorAction SilentlyContinue
Copy-Item -LiteralPath (Join-Path $backend "alembic.ini") -Destination $stageBackend -ErrorAction SilentlyContinue
# Справочник норм (data/laws) и реестр подтверждённых редакций
# (data/law_editions): без них установленное приложение не находит
# статьи и не подтверждает редакции, даже если корпус норм на месте.
$backendData = Join-Path $backend "data"
if (-not (Test-Path $backendData)) {
    throw "Нет каталога backend\data: справочник норм и реестр редакций не попадут в поставку."
}
Copy-Item -LiteralPath $backendData -Destination $stageBackend -Recurse
# Ловушка PowerShell: -Include вместе с -Recurse возвращает не только
# совпавшие файлы, а весь каталог. Из-за этого из поставки однажды исчезло
# всё backend-приложение. Здесь фильтрация явная, по имени и расширению.
Get-ChildItem -LiteralPath $stageBackend -Recurse -Force -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force
Get-ChildItem -LiteralPath $stageBackend -Recurse -Force -File -Filter "*.pyc" -ErrorAction SilentlyContinue |
    Remove-Item -Force

Copy-Item -LiteralPath (Join-Path $root "frontend") -Destination $stage -Recurse
# ВАЖНО: Destination должен быть ...\data\templates, иначе PowerShell
# скопирует СОДЕРЖИМОЕ templates в data, а приложение ищет data\templates.
$templatesStage = Join-Path $stage "data\templates"
New-Item -ItemType Directory -Force $templatesStage | Out-Null
Copy-Item -LiteralPath (Join-Path $root "data\templates\*") -Destination $templatesStage -Force

$demoStage = Join-Path $stage "data\demo"
New-Item -ItemType Directory -Force $demoStage | Out-Null
Copy-Item -Path (Join-Path $root "data\demo\*.txt") -Destination $demoStage -Force
$manifest = Join-Path $root "data\demo\manifest.json"
if (Test-Path $manifest) {
    Copy-Item -LiteralPath $manifest -Destination $demoStage -Force
}

# 5a. Корпус норм и практики. По умолчанию обязателен (проверка RAG строится на нём).
# Для осознанной сборки без корпуса укажите -AllowMissingCorpus (проверка практики/норм будет отключена).
$corpusStage = Join-Path $stage "corpus"
New-Item -ItemType Directory -Force $corpusStage | Out-Null
$lawsCorpus = Join-Path $root "artifacts\corpus\official-unverified\rag\laws.jsonl"
$practiceCorpus = Join-Path $root "artifacts\corpus\practice-unverified\rag\practice.jsonl"
if (Test-Path $lawsCorpus) {
    Copy-Item -LiteralPath $lawsCorpus -Destination (Join-Path $corpusStage "laws.jsonl")
} elseif ($AllowMissingCorpus) {
    Write-Warning "Нет корпуса норм: $lawsCorpus - проверка норм будет отключена (-AllowMissingCorpus)."
} else {
    throw "Нет корпуса норм: $lawsCorpus. Подготовьте корпус или запустите сборку с -AllowMissingCorpus."
}
if (Test-Path $practiceCorpus) {
    Copy-Item -LiteralPath $practiceCorpus -Destination (Join-Path $corpusStage "practice.jsonl")
} elseif ($AllowMissingCorpus) {
    Write-Warning "Нет корпуса практики: $practiceCorpus - проверка практики будет отключена (-AllowMissingCorpus)."
} else {
    throw "Нет корпуса практики: $practiceCorpus. Подготовьте корпус или запустите сборку с -AllowMissingCorpus."
}

# 5b. Скрипты: служебные Python и PowerShell, которые вызывает установщик.
$stageScripts = Join-Path $stage "scripts"
New-Item -ItemType Directory -Force $stageScripts | Out-Null
Copy-Item -LiteralPath (Join-Path $root "scripts\hardware_profile.py") -Destination $stageScripts
Copy-Item -LiteralPath (Join-Path $root "scripts\set_openai_key.py") -Destination $stageScripts
Copy-Item -Path (Join-Path $installer "scripts\*.ps1") -Destination $stageScripts -Force

# 6. WinSW для службы.
$winsw = Join-Path $installer "vendor\winsw.exe"
if (-not (Test-Path $winsw)) {
    throw "Нет $winsw. Скачайте WinSW x64 с github.com/winsw/winsw/releases."
}
New-Item -ItemType Directory -Force (Join-Path $stage "vendor") | Out-Null
Copy-Item -LiteralPath $winsw -Destination (Join-Path $stage "vendor\pomoshnik-service.exe")
Copy-Item -LiteralPath (Join-Path $installer "vendor\pomoshnik-service.xml") `
    -Destination (Join-Path $stage "vendor")

# 7. Ollama — опционально, без весов.
$ollamaSetup = Join-Path $installer "vendor\OllamaSetup.exe"
if (Test-Path $ollamaSetup) {
    Copy-Item -LiteralPath $ollamaSetup -Destination (Join-Path $stage "vendor")
} else {
    Write-Warning "OllamaSetup.exe не найден: первый запуск скачает установщик Ollama."
}

# Утилиты для заказчика: HWID, ID носителя, выпуск лицензии.
$toolsStage = Join-Path $stage "tools"
New-Item -ItemType Directory -Force $toolsStage | Out-Null
foreach ($tool in @("get_hwid.py", "get_usb_id.py", "license_tool.py")) {
    $src = Join-Path $root "tools\$tool"
    if (Test-Path $src) {
        Copy-Item -LiteralPath $src -Destination $toolsStage -Force
    }
}

# 8. Шаблон .env, лицензионное соглашение и launcher-файлы.
Copy-Item -LiteralPath (Join-Path $installer "env.template") `
    -Destination (Join-Path $stage ".env.template")
Copy-Item -LiteralPath (Join-Path $installer "EULA.txt") -Destination (Join-Path $stage "EULA.txt")
Copy-Item -LiteralPath (Join-Path $installer "LICENSE-PAGE.html") -Destination (Join-Path $stage "LICENSE-PAGE.html")
Copy-Item -Path (Join-Path $installer "runtime\*.cmd") `
    -Destination (Join-Path $stage "runtime") -Force

# 9. Защита от весов в поставке. Каталог runtime не обходим рекурсивно:
# там лежат wheel-файлы зависимостей (десятки тысяч файлов), а не модели.
# Рекурсивный Get-ChildItem по всему stage на 8 ГБ RAM давал OutOfMemory.
Write-Host "Проверка весов и кэша байткода..."
$weights = @()
Get-ChildItem -LiteralPath $stage -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -ne "runtime" } |
    ForEach-Object {
        if ($_.PSIsContainer) {
            $weights += Get-ChildItem -LiteralPath $_.FullName -Recurse -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Extension -in ".gguf", ".safetensors" }
        } elseif ($_.Extension -in ".gguf", ".safetensors") {
            $weights += $_
        }
    }
if ($weights) {
    $names = ($weights | ForEach-Object { $_.FullName }) -join "`n"
    throw "В stage попали веса моделей:`n$names"
}
$pycache = Get-ChildItem -LiteralPath $stageBackend -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue
if ($pycache) {
    throw "В stage попал кэш байткода: $($pycache[0].FullName)"
}

# 10. Проверка обязательных файлов.
Write-Host "Проверка обязательных файлов..."
foreach ($required in @(
    "backend\app\main.py",
    "backend\data\laws\gkk.json",
    "backend\data\laws\gpk.json",
    "backend\data\laws\nk.json",
    "backend\data\law_editions\registry.json",
    "frontend\index.html",
    "runtime\python\python.exe",
    "runtime\python\python312._pth",
    "runtime\first-run.cmd",
    "runtime\start-portable.cmd",
    "runtime\start-service-console.cmd",
    "scripts\hardware_profile.py",
    "scripts\set_openai_key.py",
    "scripts\prepare-env.ps1",
    "scripts\detect-hardware.ps1",
    "scripts\install-service.ps1",
    "scripts\uninstall-service.ps1",
    "scripts\first-run.ps1",
    "vendor\pomoshnik-service.exe",
    ".env.template",
    "EULA.txt",
    "LICENSE-PAGE.html"
)) {
    $path = Join-Path $stage $required
    if (-not (Test-Path $path)) {
        throw "В stage нет обязательного файла: $required"
    }
}

# Корпус обязателен по умолчанию; при -AllowMissingCorpus отсутствие фиксируется предупреждением.
foreach ($required in @(
    "corpus\laws.jsonl",
    "corpus\practice.jsonl"
)) {
    $path = Join-Path $stage $required
    if (-not (Test-Path $path)) {
        if ($AllowMissingCorpus) {
            Write-Warning "В stage нет файла корпуса: $required (пропуск разрешён -AllowMissingCorpus)."
        } else {
            throw "В stage нет обязательного файла корпуса: $required"
        }
    }
}

# 11. Дымовая проверка: собранный runtime должен импортировать приложение
# и обязательные библиотеки. Ошибка здесь дешевле, чем у юриста.
Write-Host "Дымовой импорт приложения..."
$prevEapSmoke = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $smokeLines = & (Join-Path $runtime "python.exe") -B -c @"
import importlib
import app.main  # noqa: F401
for name in ('lxml', 'numpy', 'jwt', 'slowapi', 'qdrant_client', 'docx', 'fitz'):
    importlib.import_module(name)
print('import-ok')
"@ 2>&1 | ForEach-Object { "$_" }
    $smokeExit = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $prevEapSmoke
}
$smokeText = ($smokeLines | Where-Object { $_ }) -join "`n"
if ($smokeExit -ne 0 -or -not ($smokeText -match '(?m)^import-ok$')) {
    throw "Собранный runtime не импортирует приложение:`n$smokeText"
}
# -B отключает запись байткода, но подчистим и на случай стороннего импорта:
# .pyc в поставке не нужны и раздувают архив.
Get-ChildItem -LiteralPath $stageBackend -Recurse -Force -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force
Write-Host "Импорт приложения в собранном runtime: OK" -ForegroundColor Green

# 12. Портативный архив: работает без прав администратора и без Inno Setup.
if (-not $SkipPortableZip) {
    Write-Host "Сборка портативного ZIP..."
    $zip = Join-Path $dist "Pomoshnik-v-sude-$Version-portable-x64.zip"
    if (Test-Path $zip) { Remove-Item -LiteralPath $zip -Force }
    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zip -CompressionLevel Optimal
    $mb = [math]::Round((Get-Item $zip).Length / 1MB, 1)
    Write-Host "Портативный архив: $zip ($mb МБ)" -ForegroundColor Green
}

# 13. Inno Setup.
$iscc = Find-Iscc
if (-not $iscc) {
    Write-Warning "Не найден ISCC.exe (Inno Setup 6): exe не собран, ZIP готов."
    Write-Host "Готово." -ForegroundColor Cyan
    exit 0
}
Write-Host "ISCC: $iscc"
Push-Location $installer
try {
    & $iscc "/DMyAppVersion=$Version" "pomoshnik-v-sude.iss"
    if ($LASTEXITCODE -ne 0) { throw "ISCC завершился с кодом $LASTEXITCODE" }
} finally {
    Pop-Location
}

$exe = Join-Path $dist "Pomoshnik-v-sude-$Version-x64.exe"
if (-not (Test-Path $exe)) { throw "Установщик не создан: $exe" }
Write-Host "Установщик: $exe" -ForegroundColor Green

# Контрольные суммы артефактов (рядом с dist), если артефакты есть.
$distArtifacts = @(
    (Join-Path $dist "Pomoshnik-v-sude-$Version-x64.exe"),
    (Join-Path $dist "Pomoshnik-v-sude-$Version-portable-x64.zip")
) | Where-Object { Test-Path $_ }
if ($distArtifacts) {
    $sumsPath = Join-Path $dist "SHA256SUMS.txt"
    $lines = foreach ($artifact in $distArtifacts) {
        $hash = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
        "{0} *{1}" -f $hash, ([System.IO.Path]::GetFileName($artifact))
    }
    $lines | Set-Content -LiteralPath $sumsPath -Encoding ascii
    Write-Host "SHA256: $sumsPath" -ForegroundColor Green
}
Write-Host "Готово." -ForegroundColor Cyan
