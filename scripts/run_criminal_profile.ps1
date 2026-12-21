<#
Уголовная версия CourtDraft AI: профиль criminal, порт 8082.
Секрет vault берётся только из переменной окружения CRIMINAL_VAULT_SECRET.
Для нагрузочного корпуса (1304 документа) запускайте с -MaxDocuments 1400.
#>

[CmdletBinding()]
param(
    [int]$Port = 8082,
    [string]$Python = 'C:\Pomoshnik-v-sude\runtime\python\python.exe',
    [int]$MaxDocuments = 500
)

$backend = Join-Path (Split-Path -Parent $PSScriptRoot) 'backend'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { $Python = 'python' }

if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable('CRIMINAL_VAULT_SECRET'))) {
    throw 'Не задан CRIMINAL_VAULT_SECRET. Укажите его в переменных окружения, не в файле.'
}

$env:PRODUCT_PROFILE = 'criminal'
$env:CRIMINAL_ENABLED = 'true'
# Явное значение важнее умолчания: для корпуса на 1304 документа нужно 1300.
$env:CASE_INGEST_MAX_DOCUMENTS = [string]$MaxDocuments
$env:STORAGE_DIR = 'data/cases/criminal'
$env:QDRANT_PATH = 'data/qdrant/criminal'
$env:RESPONSE_CACHE_PATH = 'data/cache/criminal.sqlite'
$env:PYTHONUNBUFFERED = '1'

Write-Host "Профиль: criminal, порт $Port, данные: $env:STORAGE_DIR"
Push-Location $backend
try {
    & $Python -m uvicorn app.main:app --host 0.0.0.0 --port $Port
}
finally { Pop-Location }
