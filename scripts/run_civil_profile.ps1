<#
Гражданская версия CourtDraft AI: один backend, профиль civil, порт 8081.
Свои каталоги данных, индекс и кэш — не пересекаются с уголовным профилем.
Предел документов в деле по умолчанию 500; для нагрузочного корпуса
запускайте с -MaxDocuments 1400.
#>

[CmdletBinding()]
param(
    [int]$Port = 8081,
    [string]$Python = 'C:\Pomoshnik-v-sude\runtime\python\python.exe',
    [int]$MaxDocuments = 500
)

$backend = Join-Path (Split-Path -Parent $PSScriptRoot) 'backend'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { $Python = 'python' }

$env:PRODUCT_PROFILE = 'civil'
# Явное значение важнее умолчания: для корпуса на 1304 документа нужно 1300.
$env:CASE_INGEST_MAX_DOCUMENTS = [string]$MaxDocuments
$env:STORAGE_DIR = 'data/cases/civil'
$env:QDRANT_PATH = 'data/qdrant/civil'
$env:RESPONSE_CACHE_PATH = 'data/cache/civil.sqlite'
$env:PYTHONUNBUFFERED = '1'

Write-Host "Профиль: civil, порт $Port, данные: $env:STORAGE_DIR"
Push-Location $backend
try {
    & $Python -m uvicorn app.main:app --host 0.0.0.0 --port $Port
}
finally { Pop-Location }
