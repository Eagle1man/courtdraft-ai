param(
    [Parameter(Mandatory = $true)][string]$InstallDir
)
$ErrorActionPreference = "Stop"
$python = Join-Path $InstallDir "runtime\python\python.exe"
$envFile = Join-Path $InstallDir ".env"
$hardwareFile = Join-Path $InstallDir "hardware.json"

function Set-EnvValue {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Value
    )
    $lines = if (Test-Path $envFile) { @(Get-Content -LiteralPath $envFile -Encoding utf8) } else { @() }
    $found = $false
    $out = foreach ($line in $lines) {
        if ($line -match "^\s*$([regex]::Escape($Name))=") {
            $found = $true
            "$Name=$Value"
        } else {
            $line
        }
    }
    if (-not $found) { $out = @($out) + "$Name=$Value" }
    # Без BOM: python-dotenv читает .env как utf-8, BOM ломает первый ключ.
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllLines($envFile, [string[]]$out, $utf8)
}

function Find-Ollama {
    $cmd = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"),
        (Join-Path $env:ProgramFiles "Ollama\ollama.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }
    return $null
}

function Show-Hardware {
    $hwFile = $hardwareFile
    if (-not (Test-Path $hwFile)) {
        Write-Host "Определяю железо..." -ForegroundColor Yellow
        try {
            $detect = Join-Path $InstallDir "scripts\detect-hardware.ps1"
            if (Test-Path $detect) {
                & $detect -InstallDir $InstallDir
            }
        } catch {
            Write-Host "Не удалось определить железо: $_" -ForegroundColor Yellow
            return
        }
        if (-not (Test-Path $hwFile)) {
            Write-Host "Профиль железа не создан." -ForegroundColor Yellow
            return
        }
    }
    $data = Get-Content -LiteralPath $hwFile -Raw -Encoding utf8 | ConvertFrom-Json
    Write-Host ""
    Write-Host "Железо:" -ForegroundColor Cyan
    Write-Host ("  RAM: {0} ГБ, ядер: {1}, свободно: {2} ГБ" -f `
        $data.profile.ram_gb, $data.profile.cpu_cores, $data.profile.disk_free_gb)
    Write-Host ("  GPU: {0}, VRAM: {1} ГБ" -f `
        ($(if ($data.profile.gpu_name) { $data.profile.gpu_name } else { "не обнаружен" })), `
        $data.profile.vram_gb)
    Write-Host ""
    Write-Host "Рекомендации:" -ForegroundColor Cyan
    Write-Host ("  Быстро:      {0}" -f $data.recommendation.fast_model)
    Write-Host ("  Качественно: {0}" -f $data.recommendation.quality_model)
    Write-Host ("  API:         {0}" -f $data.recommendation.api_model)
    foreach ($note in $data.recommendation.notes) {
        Write-Host ("  - {0}" -f $note)
    }
    Write-Host ""
}

function Ensure-Ollama {
    $ollama = Find-Ollama
    if ($ollama) { return $ollama }

    $setup = Join-Path $InstallDir "vendor\OllamaSetup.exe"
    # Если установщик лежит в комплекте — используем его без скачивания.
    if (-not (Test-Path $setup)) {
        Write-Host "Ollama не найдена. Скачиваю установщик автоматически..." -ForegroundColor Yellow
        Write-Host "Это нужно один раз (~1,8 ГБ). Скорость зависит от вашего интернета." -ForegroundColor Gray
        New-Item -ItemType Directory -Force (Split-Path $setup) | Out-Null
        $url = "https://github.com/ollama/ollama/releases/latest/download/OllamaSetup.exe"
        try {
            # curl с --progress-bar показывает ход загрузки
            & curl.exe -L --fail --progress-bar --retry 3 -o $setup $url
            if ($LASTEXITCODE -ne 0) { throw "скачивание завершилось с кодом $LASTEXITCODE" }
        } catch {
            Write-Host "Не удалось скачать: $($_.Exception.Message)" -ForegroundColor Red
            Write-Host "Скачайте вручную: https://ollama.com/download/windows" -ForegroundColor Yellow
            Write-Host "и положите OllamaSetup.exe в папку vendor установщика."
            return $null
        }
    }
    Write-Host "Устанавливаю Ollama (это займёт несколько минут)..." -ForegroundColor Yellow
    Start-Process -FilePath $setup -Wait -ArgumentList "/VERYSILENT"
    Start-Sleep -Seconds 3
    $ollama = Find-Ollama
    if ($ollama) { return $ollama }
    Write-Host "Ollama не установилась. Перезагрузите компьютер и повторите." -ForegroundColor Red
    return $null
}

function Pull-Model {
    param([string]$Ollama, [string]$Model)
    Write-Host "Скачиваю модель $Model ..." -ForegroundColor Yellow
    & $Ollama pull $Model
    if ($LASTEXITCODE -ne 0) { throw "ollama pull $Model завершился с кодом $LASTEXITCODE" }
    Set-EnvValue "LLM_PROVIDER" "ollama"
    Set-EnvValue "OLLAMA_ENABLED" "true"
    Set-EnvValue "OLLAMA_MODEL" $Model
}

function Import-Model {
    param([string]$Ollama)
    while ($true) {
        $folder = Read-Host "Путь к папке или флешке с .gguf"
        if ([string]::IsNullOrWhiteSpace($folder)) {
            Write-Host "Пропускаю импорт модели." -ForegroundColor Yellow
            return
        }
        $folder = $folder.Trim('"', "'", ' ', "`t")
        if (-not (Test-Path $folder)) {
            Write-Host "Папка не найдена: $folder" -ForegroundColor Red
            Write-Host "Проверьте путь (или оставьте пустым для выхода)." -ForegroundColor Yellow
            continue
        }
        $gguf = Get-ChildItem -LiteralPath $folder -Filter *.gguf -File |
            Select-Object -First 1
        if (-not $gguf) {
            Write-Host "В папке нет .gguf файлов: $folder" -ForegroundColor Red
            Write-Host "Проверьте папку (или оставьте пустым для выхода)." -ForegroundColor Yellow
            continue
        }
        break
    }

    $models = Join-Path $InstallDir "models"
    New-Item -ItemType Directory -Force $models | Out-Null
    $target = Join-Path $models $gguf.Name
    Copy-Item -LiteralPath $gguf.FullName -Destination $target -Force

    $modelfile = Join-Path $models "Modelfile"
    @"
FROM ./$($gguf.Name)
PARAMETER num_ctx 4096
PARAMETER temperature 0.1
"@ | Set-Content -LiteralPath $modelfile -Encoding utf8

    Push-Location $models
    try {
        & $Ollama create "pomoshnik-quality" -f "Modelfile"
        if ($LASTEXITCODE -ne 0) { throw "ollama create завершился с кодом $LASTEXITCODE" }
    } finally {
        Pop-Location
    }
    Set-EnvValue "LLM_PROVIDER" "ollama"
    Set-EnvValue "OLLAMA_ENABLED" "true"
    Set-EnvValue "OLLAMA_MODEL" "pomoshnik-quality"
}

function Setup-Api {
    Write-Host "Как указать путь к файлу с ключом?" -ForegroundColor Cyan
    Write-Host "  C - вставить путь из буфера обмена (рекомендуется)"
    Write-Host "  V - набрать путь вручную"
    $mode = Read-Host "Выбор [C/V]"
    while ($true) {
        if ($mode -match '^[Cc]') {
            # Копируем путь в буфер: ПКМ по файлу -> Копировать как путь.
            Add-Type -AssemblyName System.Windows.Forms -ErrorAction SilentlyContinue
            $keyPath = [System.Windows.Forms.Clipboard]::GetText()
            $keyPath = ($keyPath -split "`r?`n")[0].Trim()
            if ($keyPath) { Write-Host "Вставлено из буфера: $keyPath" -ForegroundColor Gray }
        } else {
            $keyPath = Read-Host "Путь к файлу с ключом"
        }
        if ([string]::IsNullOrWhiteSpace($keyPath)) {
            Write-Host "Пропускаю настройку API." -ForegroundColor Yellow
            return
        }
        # Кавычки и BOM из скопированного пути
        $keyPath = $keyPath.Trim('"', "'", ' ', "`t", [char]0xFEFF)
        if (-not (Test-Path -LiteralPath $keyPath)) {
            Write-Host "Файл не найден: $keyPath" -ForegroundColor Red
            Write-Host "Скопируйте путь ещё раз (ПКМ по файлу -> Копировать как путь)." -ForegroundColor Yellow
            $mode = Read-Host "C - из буфера / V - вручную / пусто - выход"
            if ([string]::IsNullOrWhiteSpace($mode)) { return }
            continue
        }
        & $python -X utf8 (Join-Path $InstallDir "scripts\set_openai_key.py") `
            --key-file $keyPath --env-file $envFile
        $rc = $LASTEXITCODE
        if ($rc -eq 0) { break }
        Write-Host "Ошибка обработки ключа (код $rc). Попробуйте другой файл." -ForegroundColor Red
    }
}

function Restart-App {
    # Не просим человека запускать вручную — делаем это сами и открываем браузер.
    # Иначе окно мастера закрывается и непонятно, что делать дальше.
    $svc = Get-Service -Name "PomoshnikVSude" -ErrorAction SilentlyContinue
    if ($svc) {
        Restart-Service -Name "PomoshnikVSude" -Force
        Write-Host "Служба перезапущена: http://127.0.0.1:8081/app" -ForegroundColor Green
        Start-Process "http://127.0.0.1:8081/app"
        return
    }

    $python = Join-Path $InstallDir "runtime\python\python.exe"
    $backend = Join-Path $InstallDir "backend"
    $envFile = Join-Path $InstallDir ".env"

    # Останавливаем прежний экземпляр, если был.
    Get-Process python -ErrorAction SilentlyContinue | Where-Object {
        try { $_.Path -like "$InstallDir*" } catch { $false }
    } | Stop-Process -Force -ErrorAction SilentlyContinue

    if (Test-Path $python) {
        Write-Host "Запускаю программу..." -ForegroundColor Yellow
        $env:PYTHONPATH = $backend
        $env:PYTHONUTF8 = "1"
        $env:PYTHONIOENCODING = "utf-8"
        Start-Process -FilePath $python `
            -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port 8080" `
            -WorkingDirectory $backend -WindowStyle Hidden | Out-Null
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue

        # Ждём готовности (до 60 секунд, на слабом CPU старт медленный).
        $ready = $false
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Seconds 2
            try {
                $r = Invoke-WebRequest -Uri "http://127.0.0.1:8080/api/info" `
                    -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
                if ($r.StatusCode -eq 200) { $ready = $true; break }
            } catch { }
        }
        if ($ready) {
            Write-Host "Программа готова. Открываю браузер..." -ForegroundColor Green
            Start-Process "http://127.0.0.1:8080/app"
        } else {
            Write-Host "Программа запускается дольше обычного." -ForegroundColor Yellow
            Write-Host "Откройте вручную: http://127.0.0.1:8080/app" -ForegroundColor Yellow
        }
    } else {
        Write-Host "Не найден файл запуска: $python" -ForegroundColor Red
    }
}

function Finish {
    param([string]$Message = "Готово.")
    $svc = Get-Service -Name "PomoshnikVSude" -ErrorAction SilentlyContinue
    $url = if ($svc) { "http://127.0.0.1:8081/app" } else { "http://127.0.0.1:8080/app" }
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host $Message -ForegroundColor Green
    Write-Host "Адрес программы: $url" -ForegroundColor Cyan
    Write-Host "Если окно браузера не появилось — откройте этот адрес вручную." -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host ""
    Read-Host "Нажмите Enter, чтобы закрыть это окно"
}

Show-Hardware

Write-Host "Что установить?" -ForegroundColor Cyan
Write-Host "  1. Лёгкая модель (1.5B, работает почти везде)"
Write-Host "  2. Качественная модель (по профилю железа)"
Write-Host "  3. Импорт GGUF с флешки"
Write-Host "  4. API-ключ (облачный провайдер)"
Write-Host "  5. Открыть лицензионное соглашение"
Write-Host "  6. Позже"
$choice = Read-Host "Выбор [1-6]"

if ($choice -eq "5") {
    $page = Join-Path $InstallDir "LICENSE-PAGE.html"
    if (Test-Path $page) {
        Write-Host "Открываю лицензионное соглашение..." -ForegroundColor Green
        Start-Process $page
    } else {
        Write-Host "Страница лицензии не найдена: $page" -ForegroundColor Red
    }
    Finish "Лицензионное соглашение открыто в браузере."
    return
}

if ($choice -in @("1", "2")) {
    $ollama = Ensure-Ollama
    if (-not $ollama) { exit 2 }
    if ($choice -eq "1") {
        $model = "qwen2.5:1.5b"
    } else {
        if (Test-Path $hardwareFile) {
            $data = Get-Content -LiteralPath $hardwareFile -Raw -Encoding utf8 | ConvertFrom-Json
            $model = $data.recommendation.quality_model
        } else {
            $model = "qwen2.5:7b"
        }
    }
    Pull-Model -Ollama $ollama -Model $model
    Restart-App
    Finish "Модель $model установлена. Программа готова к работе."
    return
}

if ($choice -eq "3") {
    $ollama = Ensure-Ollama
    if (-not $ollama) { exit 2 }
    Import-Model -Ollama $ollama
    Restart-App
    Finish "Модель импортирована. Программа готова к работе."
    return
}

if ($choice -eq "4") {
    Setup-Api
    Restart-App
    Finish "API-ключ подключён. Программа готова к работе."
    return
}

Write-Host "Настройка отложена. Приложение будет работать в демонстрационном режиме." `
    -ForegroundColor Yellow
Restart-App
Finish "Настройка отложена. Программа открыта в демонстрационном режиме."
