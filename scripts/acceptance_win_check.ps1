<#
.SYNOPSIS
  Автоматизированная проверка установленного/портативного «Помощник в суде» 1.1.0.

.DESCRIPTION
  Read-only приёмка: health, состав поставки, отсутствие весов, служба Windows,
  базовая проверка сценария «только ПРОЕКТ». Не устанавливает и не удаляет данные.
  Не логирует тексты документов/ПДн — только статусы и пути.

.PARAMETER Port
  Порт приложения (portable/ручной запуск). По умолчанию 8080.

.PARAMETER ServicePort
  Порт службы Windows. По умолчанию 8081.

.PARAMETER InstallDir
  Каталог установки/распаковки. Если не задан — используется каталог скрипта/корень проекта.

.PARAMETER DataDir
  Каталог данных (ProgramData/LocalAppData). Если задан — проверяется, что он вне InstallDir.

.PARAMETER Json
  Вывод результата в JSON.

.EXAMPLE
  .\scripts\acceptance_win_check.ps1 -Port 18099 -ServicePort 18098
#>
[CmdletBinding()]
param(
    [int]$Port = 8080,
    [int]$ServicePort = 8081,
    [string]$InstallDir = '',
    [string]$DataDir = '',
    [string]$ExpectedVersion = '1.1.0',
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Итоговый массив результатов. Каждый элемент: Id, Status, Detail.
$script:Results = New-Object System.Collections.Generic.List[object]

function Add-Result {
    param(
        [Parameter(Mandatory)][string]$Id,
        [Parameter(Mandatory)][ValidateSet('PASS', 'FAIL', 'SKIP')][string]$Status,
        [Parameter(Mandatory)][string]$Detail
    )
    $item = [pscustomobject]@{
        Id     = $Id
        Status = $Status
        Detail = $Detail
    }
    [void]$script:Results.Add($item)
}

function Get-NormalizedPath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return '' }
    $full = [System.IO.Path]::GetFullPath($Path)
    return $full.TrimEnd('\', '/').ToLowerInvariant()
}

function Test-PathUnder {
    param(
        [Parameter(Mandatory)][string]$Child,
        [Parameter(Mandatory)][string]$Parent
    )
    $childNorm = Get-NormalizedPath -Path $Child
    $parentNorm = Get-NormalizedPath -Path $Parent
    if ($childNorm -eq '' -or $parentNorm -eq '') { return $false }
    $prefix = $parentNorm + '\'
    return ($childNorm -eq $parentNorm) -or $childNorm.StartsWith($prefix)
}

function Resolve-InstallRoot {
    param([string]$InstallDirParam)
    if (-not [string]::IsNullOrWhiteSpace($InstallDirParam)) {
        return [System.IO.Path]::GetFullPath($InstallDirParam)
    }
    # По умолчанию: корень репозитория/установки (родитель каталога scripts).
    return (Split-Path -Parent $PSScriptRoot)
}

function Invoke-HealthCheck {
    param(
        [Parameter(Mandatory)][string]$IdPrefix,
        [Parameter(Mandatory)][int]$TargetPort,
        [Parameter(Mandatory)][string]$Label
    )
    $url = "http://127.0.0.1:$TargetPort/api/health"
    $response = $null
    try {
        $response = Invoke-WebRequest -Uri $url -Method Get -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
    } catch {
        $httpStatus = $null
        try {
            if ($null -ne $_.Exception.Response -and $null -ne $_.Exception.Response.StatusCode) {
                $httpStatus = [int]$_.Exception.Response.StatusCode
            }
        } catch { $httpStatus = $null }

        if ($null -ne $httpStatus) {
            # Сервис ответил HTTP-ошибкой (не таймаут/не отказ соединения) — это FAIL, не SKIP.
            # Тело ответа не читаем (может содержать лишние данные) и не логируем.
            Add-Result -Id "${IdPrefix}-HEALTH" -Status 'FAIL' -Detail "$Label ответил HTTP $httpStatus на /api/health (ожидался успешный HTTP с JSON)."
            Add-Result -Id "${IdPrefix}-VERSION" -Status 'FAIL' -Detail "${Label}: версия не проверена (health вернул HTTP $httpStatus)."
            # Сервис доступен по сети — UI и final gate проверим отдельными запросами ниже.
            $response = $null
        } else {
            $reason = $_.Exception.Message
            # Не логируем тело ответа; только причина недоступности.
            Add-Result -Id "${IdPrefix}-HEALTH" -Status 'SKIP' -Detail "$Label недоступен ($url): $reason"
            Add-Result -Id "${IdPrefix}-VERSION" -Status 'SKIP' -Detail "${Label}: версия не проверена (health недоступен)."
            Add-Result -Id "${IdPrefix}-UI" -Status 'SKIP' -Detail "${Label}: UI не проверен (health недоступен)."
            Add-Result -Id "${IdPrefix}-FINAL-GATE" -Status 'SKIP' -Detail "${Label}: гейт final не проверен (health недоступен)."
            return $null
        }
    }

    $parsed = $null
    if ($null -ne $response) {
        $statusCode = [int]$response.StatusCode
        $content = [string]$response.Content
        try {
            $parsed = $content | ConvertFrom-Json -ErrorAction Stop
        } catch {
            Add-Result -Id "${IdPrefix}-HEALTH" -Status 'FAIL' -Detail "$Label ответил HTTP $statusCode, но JSON health не разобран: $($_.Exception.Message)"
            Add-Result -Id "${IdPrefix}-VERSION" -Status 'FAIL' -Detail "${Label}: версия не проверена (health JSON невалиден)."
            # UI и final всё равно попробуем проверить ниже через отдельные запросы.
            $parsed = $null
        }
    }

    if ($null -ne $parsed) {
        $healthStatus = ''
        $version = ''
        $componentsCount = -1
        $componentNames = @()
        try {
            if ($null -ne $parsed.PSObject.Properties['status']) { $healthStatus = [string]$parsed.status }
            if ($null -ne $parsed.PSObject.Properties['version']) { $version = [string]$parsed.version }
            if ($null -ne $parsed.PSObject.Properties['components'] -and $null -ne $parsed.components) {
                $components = @($parsed.components)
                $componentsCount = $components.Count
                foreach ($c in $components) {
                    if ($null -ne $c -and $null -ne $c.PSObject.Properties['name']) {
                        $componentNames += [string]$c.name
                    }
                }
            }
        } catch {
            Add-Result -Id "${IdPrefix}-HEALTH" -Status 'FAIL' -Detail "${Label}: ошибка чтения полей health: $($_.Exception.Message)"
            return $null
        }

        if ($healthStatus -ne '' -and $version -ne '' -and $componentsCount -ge 0) {
            $namesText = ''
            if ($componentNames.Count -gt 0) { $namesText = '; components=' + ($componentNames -join ',') }
            Add-Result -Id "${IdPrefix}-HEALTH" -Status 'PASS' -Detail "$Label HTTP $statusCode; status=$healthStatus; version=$version; components_count=$componentsCount$namesText"
        } else {
            Add-Result -Id "${IdPrefix}-HEALTH" -Status 'FAIL' -Detail "$Label HTTP $statusCode; неполный health (status/version/components обязательны)."
        }

        if ($version -eq $ExpectedVersion) {
            Add-Result -Id "${IdPrefix}-VERSION" -Status 'PASS' -Detail "${Label}: version='$version' (ожидалось '$ExpectedVersion')."
        } elseif ($version -eq '') {
            Add-Result -Id "${IdPrefix}-VERSION" -Status 'FAIL' -Detail "${Label}: поле version отсутствует или пустое (ожидалось '$ExpectedVersion')."
        } else {
            Add-Result -Id "${IdPrefix}-VERSION" -Status 'FAIL' -Detail "${Label}: version='$version' (ожидалось '$ExpectedVersion')."
        }
    }

    # Проверка UI / (read-only). Не создаём дела и не мутируем состояние.
    $uiUrl = "http://127.0.0.1:$TargetPort/"
    try {
        $ui = Invoke-WebRequest -Uri $uiUrl -Method Get -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
        $uiCode = [int]$ui.StatusCode
        if ($uiCode -eq 200) {
            Add-Result -Id "${IdPrefix}-UI" -Status 'PASS' -Detail "${Label}: UI $uiUrl ответил HTTP 200."
        } else {
            Add-Result -Id "${IdPrefix}-UI" -Status 'FAIL' -Detail "${Label}: UI $uiUrl ответил HTTP $uiCode (ожидался 200)."
        }
    } catch {
        $uiStatus = $null
        try {
            if ($null -ne $_.Exception.Response -and $null -ne $_.Exception.Response.StatusCode) {
                $uiStatus = [int]$_.Exception.Response.StatusCode
            }
        } catch { $uiStatus = $null }
        if ($null -ne $uiStatus) {
            Add-Result -Id "${IdPrefix}-UI" -Status 'FAIL' -Detail "${Label}: UI $uiUrl ответил HTTP $uiStatus (ожидался 200)."
        } else {
            Add-Result -Id "${IdPrefix}-UI" -Status 'FAIL' -Detail "${Label}: UI $uiUrl недоступен: $($_.Exception.Message)"
        }
    }

    # Безопасная проверка гейта final: GET на несуществующий draft. Мутаций нет.
    # Ожидаем, что endpoint не вернёт 200 с авто-утверждённым финалом.
    $finalUrl = "http://127.0.0.1:$TargetPort/api/drafts/00000000-0000-0000-0000-000000000000/final"
    try {
        $finalResp = Invoke-WebRequest -Uri $finalUrl -Method Get -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
        $finalCode = [int]$finalResp.StatusCode
        # 200 здесь подозрителен для несуществующего draft; фиксируем как FAIL.
        Add-Result -Id "${IdPrefix}-FINAL-GATE" -Status 'FAIL' -Detail "${Label}: GET /api/drafts/.../final вернул HTTP $finalCode (ожидался не-200: 401/403/404/405/409/422)."
    } catch {
        $finalStatus = $null
        try {
            if ($null -ne $_.Exception.Response -and $null -ne $_.Exception.Response.StatusCode) {
                $finalStatus = [int]$_.Exception.Response.StatusCode
            }
        } catch { $finalStatus = $null }
        if ($null -ne $finalStatus) {
            $acceptable = @(401, 403, 404, 405, 409, 422)
            if ($acceptable -contains $finalStatus) {
                Add-Result -Id "${IdPrefix}-FINAL-GATE" -Status 'PASS' -Detail "${Label}: GET /api/drafts/.../final вернул HTTP $finalStatus (авто-финализация не подтверждена; мутаций не было)."
            } else {
                Add-Result -Id "${IdPrefix}-FINAL-GATE" -Status 'FAIL' -Detail "${Label}: GET /api/drafts/.../final вернул неожиданный HTTP $finalStatus (ожидался один из: 401/403/404/405/409/422)."
            }
        } else {
            Add-Result -Id "${IdPrefix}-FINAL-GATE" -Status 'SKIP' -Detail "${Label}: гейт final не проверен (нет HTTP-статуса): $($_.Exception.Message)"
        }
    }

    return $parsed
}

function Check-Registry {
    param([Parameter(Mandatory)][string]$Root)
    $path = Join-Path $Root 'backend\data\law_editions\registry.json'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        Add-Result -Id 'D-REGISTRY' -Status 'FAIL' -Detail "Не найден файл: $path"
        return
    }
    try {
        $raw = Get-Content -LiteralPath $path -Raw -Encoding UTF8
        $obj = $raw | ConvertFrom-Json -ErrorAction Stop
        $entries = $null
        if ($null -ne $obj.PSObject.Properties['entries']) { $entries = @($obj.entries) }
        if ($null -eq $entries) {
            Add-Result -Id 'D-REGISTRY' -Status 'FAIL' -Detail "registry.json не содержит поле entries: $path"
            return
        }
        $count = $entries.Count
        if ($count -gt 0) {
            Add-Result -Id 'D-REGISTRY' -Status 'PASS' -Detail "registry.json валиден, entries=${count}: $path"
        } else {
            Add-Result -Id 'D-REGISTRY' -Status 'FAIL' -Detail "registry.json валиден, но entries=0: $path"
        }
    } catch {
        Add-Result -Id 'D-REGISTRY' -Status 'FAIL' -Detail "registry.json невалиден ($path): $($_.Exception.Message)"
    }
}

function Check-LawFiles {
    param([Parameter(Mandatory)][string]$Root)
    $dir = Join-Path $Root 'backend\data\laws'
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
        Add-Result -Id 'D-LAWS' -Status 'FAIL' -Detail "Не найден каталог: $dir"
        return
    }
    $files = @(Get-ChildItem -LiteralPath $dir -Filter '*.json' -File -ErrorAction SilentlyContinue)
    if ($files.Count -le 0) {
        Add-Result -Id 'D-LAWS' -Status 'FAIL' -Detail "В каталоге нет *.json файлов: $dir"
        return
    }
    $bad = @()
    foreach ($f in $files) {
        try {
            $raw = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8
            $raw | ConvertFrom-Json -ErrorAction Stop | Out-Null
        } catch {
            $bad += $f.Name
        }
    }
    if ($bad.Count -eq 0) {
        Add-Result -Id 'D-LAWS' -Status 'PASS' -Detail "JSON законов валидны: count=$($files.Count); dir=$dir"
    } else {
        Add-Result -Id 'D-LAWS' -Status 'FAIL' -Detail "Невалидные JSON в laws (count=$($bad.Count)): $($bad -join ', ')"
    }
}

function Check-Corpus {
    param([Parameter(Mandatory)][string]$Root)
    $path = Join-Path $Root 'corpus\laws.jsonl'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        Add-Result -Id 'D-CORPUS' -Status 'FAIL' -Detail "Не найден файл: $path"
        return
    }
    try {
        $item = Get-Item -LiteralPath $path -ErrorAction Stop
        if ($item.Length -gt 0) {
            Add-Result -Id 'D-CORPUS' -Status 'PASS' -Detail "corpus/laws.jsonl найден (bytes=$($item.Length)): $path"
        } else {
            Add-Result -Id 'D-CORPUS' -Status 'FAIL' -Detail "corpus/laws.jsonl пустой: $path"
        }
    } catch {
        Add-Result -Id 'D-CORPUS' -Status 'FAIL' -Detail "Не удалось прочитать corpus/laws.jsonl ($path): $($_.Exception.Message)"
    }
}

function Check-NoWeights {
    param([Parameter(Mandatory)][string]$Root)
    if (-not (Test-Path -LiteralPath $Root -PathType Container)) {
        Add-Result -Id 'W-NO-WEIGHTS' -Status 'FAIL' -Detail "Каталог программы не найден: $Root"
        return
    }
    $found = @()
    try {
        $found = @(Get-ChildItem -LiteralPath $Root -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Extension -in '.gguf', '.safetensors' } |
            Select-Object -ExpandProperty FullName)
    } catch {
        Add-Result -Id 'W-NO-WEIGHTS' -Status 'FAIL' -Detail "Ошибка поиска весов в ${Root}: $($_.Exception.Message)"
        return
    }
    if ($found.Count -eq 0) {
        Add-Result -Id 'W-NO-WEIGHTS' -Status 'PASS' -Detail "Файлы *.gguf/*.safetensors не найдены в каталоге программы: $Root"
    } else {
        # Показываем только пути (без содержимого), ограничиваем список.
        $sample = @($found | Select-Object -First 10)
        $suffix = ''
        if ($found.Count -gt 10) { $suffix = "; ... и ещё $($found.Count - 10)" }
        Add-Result -Id 'W-NO-WEIGHTS' -Status 'FAIL' -Detail "Найдены запрещённые файлы весов (count=$($found.Count)): $($sample -join ' | ')$suffix"
    }
}

function Check-DataDirOutsideInstall {
    param(
        [string]$InstallRoot,
        [string]$DataDirParam
    )
    if ([string]::IsNullOrWhiteSpace($DataDirParam)) {
        Add-Result -Id 'W-DATA-OUTSIDE' -Status 'SKIP' -Detail 'DataDir не задан (-DataDir), проверка пропущена.'
        return
    }
    if ([string]::IsNullOrWhiteSpace($InstallRoot)) {
        Add-Result -Id 'W-DATA-OUTSIDE' -Status 'SKIP' -Detail 'InstallDir не задан/не определён, сравнение путей пропущено.'
        return
    }
    $dataNorm = Get-NormalizedPath -Path $DataDirParam
    $installNorm = Get-NormalizedPath -Path $InstallRoot
    if ($dataNorm -eq '') {
        Add-Result -Id 'W-DATA-OUTSIDE' -Status 'FAIL' -Detail 'DataDir задан, но путь пуст после нормализации.'
        return
    }
    if (Test-PathUnder -Child $dataNorm -Parent $installNorm) {
        Add-Result -Id 'W-DATA-OUTSIDE' -Status 'FAIL' -Detail "DataDir находится внутри InstallDir (небезопасно для обновлений): data='$dataNorm'; install='$installNorm'"
    } else {
        Add-Result -Id 'W-DATA-OUTSIDE' -Status 'PASS' -Detail "DataDir вне InstallDir: data='$dataNorm'; install='$installNorm'"
    }
}

function Check-WindowsService {
    param([int]$ExpectedPort)
    $serviceName = 'PomoshnikVSude'
    $svc = $null
    try {
        $svc = Get-Service -Name $serviceName -ErrorAction Stop
    } catch {
        Add-Result -Id 'S-SERVICE' -Status 'SKIP' -Detail "Служба $serviceName не найдена (Get-Service): $($_.Exception.Message)"
        Add-Result -Id 'S-SERVICE-PORT' -Status 'SKIP' -Detail "Порт службы $ExpectedPort не проверен (служба не найдена)."
        return
    }

    $status = [string]$svc.Status
    $startType = ''
    try {
        # StartType доступен в PowerShell 5.1 у объекта ServiceController.
        if ($null -ne $svc.PSObject.Properties['StartType']) {
            $startType = [string]$svc.StartType
        }
    } catch { $startType = '' }
    if ($startType -eq '') {
        try {
            $cim = Get-CimInstance Win32_Service -Filter "Name='$serviceName'" -ErrorAction SilentlyContinue
            if ($null -ne $cim -and $null -ne $cim.StartMode) { $startType = [string]$cim.StartMode }
        } catch { $startType = '' }
    }

    $detail = "Служба ${serviceName}: Status=$status"
    if ($startType -ne '') { $detail += "; StartType=$startType" }
    $detail += "; expected_port=$ExpectedPort"

    if ($status -eq 'Running') {
        Add-Result -Id 'S-SERVICE' -Status 'PASS' -Detail $detail
    } else {
        Add-Result -Id 'S-SERVICE' -Status 'FAIL' -Detail $detail
    }

    # Проверяем, слушает ли ожидаемый порт. Это не доказывает принадлежность порта службе,
    # но фиксирует наблюдаемое состояние.
    try {
        $conn = Get-NetTCPConnection -LocalPort $ExpectedPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $conn) {
            $owning = ''
            try { $owning = [string]$conn.OwningProcess } catch { $owning = '' }
            $portDetail = "Порт $ExpectedPort слушается (Listen)"
            if ($owning -ne '') { $portDetail += "; OwningProcess=$owning" }
            Add-Result -Id 'S-SERVICE-PORT' -Status 'PASS' -Detail $portDetail
        } else {
            Add-Result -Id 'S-SERVICE-PORT' -Status 'FAIL' -Detail "Порт $ExpectedPort не слушается (Listen не найден)."
        }
    } catch {
        Add-Result -Id 'S-SERVICE-PORT' -Status 'SKIP' -Detail "Не удалось проверить порт ${ExpectedPort}: $($_.Exception.Message)"
    }
}

function Write-TextReport {
    param([object[]]$Items)
    $pass = @($Items | Where-Object { $_.Status -eq 'PASS' }).Count
    $fail = @($Items | Where-Object { $_.Status -eq 'FAIL' }).Count
    $skip = @($Items | Where-Object { $_.Status -eq 'SKIP' }).Count

    Write-Host ''
    Write-Host ("==> Приёмка «Помощник в суде» (read-only), expected={0}" -f $ExpectedVersion) -ForegroundColor Cyan
    Write-Host ("    Port={0} ServicePort={1}" -f $Port, $ServicePort) -ForegroundColor DarkGray
    Write-Host ("    InstallDir={0}" -f $script:InstallRoot) -ForegroundColor DarkGray
    if (-not [string]::IsNullOrWhiteSpace($DataDir)) {
        Write-Host ("    DataDir={0}" -f $DataDir) -ForegroundColor DarkGray
    }
    Write-Host ''

    foreach ($r in $Items) {
        $color = 'Yellow'
        if ($r.Status -eq 'PASS') { $color = 'Green' }
        if ($r.Status -eq 'FAIL') { $color = 'Red' }
        $line = "[{0}] {1}: {2}" -f $r.Status, $r.Id, $r.Detail
        Write-Host $line -ForegroundColor $color
    }

    Write-Host ''
    Write-Host ("Итог: PASS={0} FAIL={1} SKIP={2}" -f $pass, $fail, $skip) -ForegroundColor Cyan
    if ($fail -gt 0) {
        Write-Host 'Результат: FAIL (есть ошибки)' -ForegroundColor Red
    } else {
        Write-Host 'Результат: PASS (ошибок нет; SKIP не блокирует)' -ForegroundColor Green
    }
}

# --- main ---
$script:InstallRoot = Resolve-InstallRoot -InstallDirParam $InstallDir

# 1) Health/UI/final gate на основном порту и порту службы.
Invoke-HealthCheck -IdPrefix 'H-PORT' -TargetPort $Port -Label "Порт $Port" | Out-Null
Invoke-HealthCheck -IdPrefix 'H-SVC' -TargetPort $ServicePort -Label "Порт службы $ServicePort" | Out-Null

# 2) Наличие и валидность данных поставки.
Check-Registry -Root $script:InstallRoot
Check-LawFiles -Root $script:InstallRoot
Check-Corpus -Root $script:InstallRoot

# 3) Отсутствие весов в каталоге программы.
Check-NoWeights -Root $script:InstallRoot

# 4) Данные вне каталога программы.
Check-DataDirOutsideInstall -InstallRoot $script:InstallRoot -DataDirParam $DataDir

# 5) Служба Windows.
Check-WindowsService -ExpectedPort $ServicePort

# 6) Вывод и код выхода.
$items = @($script:Results.ToArray())
$failCount = @($items | Where-Object { $_.Status -eq 'FAIL' }).Count

if ($Json) {
    $payload = [pscustomobject]@{
        tool             = 'acceptance_win_check'
        expected_version = $ExpectedVersion
        port         = $Port
        service_port = $ServicePort
        install_dir  = $script:InstallRoot
        data_dir     = $DataDir
        summary      = [pscustomobject]@{
            pass = @($items | Where-Object { $_.Status -eq 'PASS' }).Count
            fail = $failCount
            skip = @($items | Where-Object { $_.Status -eq 'SKIP' }).Count
        }
        results      = $items
    }
    $payload | ConvertTo-Json -Depth 8
} else {
    Write-TextReport -Items $items
}

if ($failCount -gt 0) { exit 1 }
exit 0
