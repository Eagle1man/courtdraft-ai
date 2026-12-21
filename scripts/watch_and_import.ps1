<#
Мониторинг папки выгрузки и автозапуск импорта.

Восстановлено из карантина с двумя отличиями:
  * путь к выгрузке передаётся параметром, а не зашит в код;
  * секрет псевдонимизации берётся из криптографического RNG.

Если файл основания не указан, импортёр честно пишет в манифест
"разрешение не проверено" — поддельного документа не создаётся.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$InputPath,
    [ValidateSet('law', 'practice', 'auto', '')]
    [string]$Kind = 'practice',
    [int]$DebounceSeconds = 10,
    [string]$LicensePath = '',
    [string]$LicenseWaiver = 'основание не предоставлено',
    [switch]$WaiverTraining,
    [string]$Python = 'C:\Pomoshnik-v-sude\runtime\python\python.exe',
    [string]$Importer = 'D:\courtdraft-ai-t1079\backend\scripts\import_corpus.py'
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent (Split-Path -Parent $Importer)
$LogDir = Join-Path $RepoRoot 'artifacts\corpus'
$LogPath = Join-Path $LogDir 'auto_import.log'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-Log([string]$Message) {
    $line = "[" + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "] " + $Message
    Write-Host $line
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

foreach ($required in @($Python, $Importer, $InputPath)) {
    if (-not (Test-Path -LiteralPath $required)) {
        Write-Log "Не найден путь: $required"
        exit 1
    }
}
if ($LicensePath -and -not (Test-Path -LiteralPath $LicensePath -PathType Leaf)) {
    Write-Log "Не найден файл основания: $LicensePath"
    exit 1
}

$watcher = New-Object System.IO.FileSystemWatcher
$watcher.Path = $InputPath
$watcher.Filter = '*.*'
$watcher.IncludeSubdirectories = $true
$watcher.EnableRaisingEvents = $true

$script:lastChange = $null
$script:importing = $false
foreach ($eventName in 'Created', 'Changed', 'Renamed') {
    Register-ObjectEvent $watcher $eventName -Action { $script:lastChange = Get-Date } | Out-Null
}

Write-Log "Мониторинг: $InputPath | тип: $Kind | задержка: ${DebounceSeconds}с"

while ($true) {
    Start-Sleep -Seconds 3
    if (-not $script:lastChange -or $script:importing) { continue }
    if (((Get-Date) - $script:lastChange).TotalSeconds -lt $DebounceSeconds) { continue }

    $script:importing = $true
    try {
        $secretBytes = New-Object byte[] 32
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($secretBytes) }
        finally { $rng.Dispose() }
        $env:CORPUS_PSEUDONYM_SECRET = [Convert]::ToBase64String($secretBytes)

        $outPath = Join-Path $RepoRoot ('artifacts\corpus\auto-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        $cliArgs = @('--input', $InputPath, '--out', $outPath,
                     '--mask-secret-env', 'CORPUS_PSEUDONYM_SECRET', '--overwrite')
        if ($Kind -and $Kind -ne 'auto') { $cliArgs += @('--kind', $Kind) }
        if ($LicensePath) {
            $cliArgs += @('--license', $LicensePath)
        }
        else {
            $cliArgs += @('--license-waiver', $LicenseWaiver)
            if ($WaiverTraining) { $cliArgs += '--waiver-training' }
        }

        Write-Log "Запуск импорта → $outPath"
        Push-Location (Split-Path -Parent $Importer)
        try {
            & $Python $Importer @cliArgs
            $code = $LASTEXITCODE
        }
        finally { Pop-Location }
        if ($code -eq 0) { Write-Log "Успех: $outPath" }
        else { Write-Log "Ошибка импорта, код $code" }
    }
    finally {
        $script:lastChange = $null
        $script:importing = $false
    }
    Start-Sleep -Seconds 30
}
