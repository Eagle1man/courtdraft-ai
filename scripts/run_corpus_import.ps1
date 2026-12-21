<#
Запуск импортёра лицензированной выгрузки в корпус.

Достаточно запустить скрипт без параметров: он спросит только путь к
выгрузке. Файл основания corpus_license.json ищется рядом с выгрузкой,
каталог результата создаётся в artifacts\corpus, секрет псевдонимизации
генерируется автоматически и никуда не сохраняется.

  .\scripts\run_corpus_import.ps1

С параметрами:

  .\scripts\run_corpus_import.ps1 `
    -InputPath D:\garant-export `
    -LicensePath D:\garant-export\corpus_license.json `
    -Out ..\artifacts\corpus\garant-2026-11

Подробности: docs/corpus/IMPORT.md
#>

[CmdletBinding()]
param(
    [string[]]$InputPath = @(),
    [string]$LicensePath = '',
    [string]$LicenseWaiver = 'основание не предоставлено',
    [switch]$AllowUnverified,
    [switch]$WaiverTraining,
    [string]$OutPath = '',
    [string]$Kind = '',
    [string]$Code = '',
    [string]$RegistryEdition = '',
    [string]$KnownNames = '',
    [switch]$SkipRegistry,
    [switch]$InstallRegistry,
    [switch]$Overwrite,
    [switch]$OverwriteRegistry,
    [switch]$DryRun,
    [string]$Python = 'C:\Pomoshnik-v-sude\runtime\python\python.exe'
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $repoRoot 'backend'
$importer = Join-Path $backendDir 'scripts\import_corpus.py'

if (-not (Test-Path -LiteralPath $importer -PathType Leaf)) {
    # Скрипт часто копируют в рабочую установку C:\Pomoshnik-v-sude,
    # где backend — старая копия без импортёра. Берём импортёр из репозитория.
    $repoImporter = 'D:\courtdraft-ai-t1079\backend\scripts\import_corpus.py'
    if (Test-Path -LiteralPath $repoImporter -PathType Leaf) {
        $importer = $repoImporter
        $backendDir = Split-Path -Parent (Split-Path -Parent $importer)
        $repoRoot = Split-Path -Parent $backendDir
    }
    else {
        throw "Не найден импортёр: $importer. Запустите скрипт из D:\courtdraft-ai-t1079\scripts\."
    }
}

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    $Python = 'python'
}
if (-not (Test-Path -LiteralPath $importer -PathType Leaf)) {
    throw "Не найден импортёр: $importer"
}

if ($InputPath.Count -eq 0) {
    $answer = Read-Host 'Путь к выгрузке (файл или каталог; несколько — через ;)'
    $InputPath = @($answer -split ';' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}
if ($InputPath.Count -eq 0) {
    throw 'Не указан путь к выгрузке.'
}

foreach ($item in $InputPath) {
    if (-not (Test-Path -LiteralPath $item)) {
        throw "Не найден путь выгрузки: $item"
    }
}

if ([string]::IsNullOrWhiteSpace($LicensePath)) {
    $first = $InputPath[0]
    if (Test-Path -LiteralPath $first -PathType Container) {
        $baseDir = $first
    }
    else {
        $baseDir = Split-Path -Parent $first
    }
    $candidate = Join-Path $baseDir 'corpus_license.json'
    if (Test-Path -LiteralPath $candidate -PathType Leaf) {
        $LicensePath = $candidate
    }
    else {
        if ($AllowUnverified) {
            Write-Host 'ВНИМАНИЕ: файл основания не указан. В манифест будет записано «разрешение не проверено».'
        }
        else {
            $LicensePath = Read-Host 'Путь к файлу основания (или задайте -AllowUnverified)'
        }
    }
}
if ($LicensePath -and -not (Test-Path -LiteralPath $LicensePath -PathType Leaf)) {
    throw "Не найден файл основания: $LicensePath"
}

if ([string]::IsNullOrWhiteSpace($OutPath)) {
    $OutPath = Join-Path $repoRoot ('artifacts\corpus\import-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
}

# Секрет не придумывает человек: случайные 32 байта живут только в
# переменной окружения этого процесса. Токены устойчивы внутри одного
# корпуса, но не между запусками — это допустимо для обучающей выборки.
$secretBytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $rng.GetBytes($secretBytes)
}
finally {
    $rng.Dispose()
}
$env:CORPUS_PSEUDONYM_SECRET = [Convert]::ToBase64String($secretBytes)
$secretBytes = $null

$cliArgs = New-Object System.Collections.Generic.List[string]
foreach ($item in $InputPath) {
    $cliArgs.Add('--input')
    $cliArgs.Add($item)
}
if ($LicensePath) {
    $cliArgs.Add('--license')
    $cliArgs.Add($LicensePath)
}
else {
    $cliArgs.Add('--license-waiver')
    $cliArgs.Add($LicenseWaiver)
    if ($WaiverTraining) {
        $cliArgs.Add('--waiver-training')
    }
}
$cliArgs.Add('--out')
$cliArgs.Add($OutPath)
$cliArgs.Add('--mask-secret-env')
$cliArgs.Add('CORPUS_PSEUDONYM_SECRET')

if ($Kind) {
    $cliArgs.Add('--kind')
    $cliArgs.Add($Kind)
}
if ($Code) {
    $cliArgs.Add('--code')
    $cliArgs.Add($Code)
}
if ($RegistryEdition) {
    $cliArgs.Add('--registry-edition')
    $cliArgs.Add($RegistryEdition)
}
if ($KnownNames) {
    $cliArgs.Add('--known-names')
    $cliArgs.Add($KnownNames)
}
if ($SkipRegistry) {
    $cliArgs.Add('--skip-registry')
}
if ($InstallRegistry) {
    $cliArgs.Add('--install-registry')
}
if ($Overwrite) {
    $cliArgs.Add('--overwrite')
}
if ($OverwriteRegistry) {
    $cliArgs.Add('--overwrite-registry')
}
if ($DryRun) {
    $cliArgs.Add('--dry-run')
}

$pyArgs = $cliArgs.ToArray()

Write-Host "Выгрузка: $($InputPath.Count) путь(ей)"
Write-Host "Основание: $(if ($LicensePath) { $LicensePath } else { 'НЕ ПРОВЕРЕНО: ' + $LicenseWaiver })"
Write-Host 'Секрет обезличивания сгенерирован автоматически и не сохраняется.'
if ($DryRun) {
    Write-Host 'Режим проверки: на диск ничего не пишется.'
}

Push-Location $backendDir
try {
    & $Python $importer @pyArgs
    $exitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}

if ($exitCode -ne 0) {
    Write-Error "Импорт отклонён, код возврата $exitCode. Корпус не использован."
    exit $exitCode
}

if (-not $DryRun) {
    Write-Host "Манифест корпуса: $(Join-Path $OutPath 'manifest.json')"
    Write-Host 'Проверьте манифест и обезличивание практики перед использованием.'
}
exit 0
