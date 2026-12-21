param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [Parameter(Mandatory = $true)][string]$DataDir,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$template = Join-Path $InstallDir ".env.template"
$envFile = Join-Path $InstallDir ".env"

if (-not (Test-Path $template)) { throw "Нет шаблона .env: $template" }
if ((Test-Path $envFile) -and -not $Force) {
    # Повторный запуск установщика не должен затирать ключи: с новым
    # SECRET_KEY перестают читаться прежние сессии, а человек этого не ждёт.
    Write-Host "Файл настроек уже есть, оставлен без изменений: $envFile" -ForegroundColor Yellow
    exit 0
}

$dataDirFull = [IO.Path]::GetFullPath($DataDir)
$casesDir = Join-Path $dataDirFull "cases"
$documentsDir = Join-Path $casesDir "documents"
$dbPath = Join-Path $casesDir "pomoshnik.db"
$runsDir = Join-Path $dataDirFull "runs"
$auditDir = Join-Path $dataDirFull "audit"
$qdrantDir = Join-Path $dataDirFull "qdrant"

foreach ($dir in @($dataDirFull, $casesDir, $documentsDir, $runsDir, $auditDir, $qdrantDir)) {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
}

function To-EnvPath {
    param([string]$Path)
    # В .env обратный слэш читается как escape-последовательность.
    return $Path.Replace('\', '/')
}

# SQLite-URL: три слэша и прямые слэши, иначе SQLAlchemy ищет файл от корня диска.
$dbUrl = "sqlite+aiosqlite:///" + (To-EnvPath $dbPath)

$secret = ([guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N'))
$sessionSecret = ([guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N'))

$corpusLaws = To-EnvPath (Join-Path $InstallDir "corpus\laws.jsonl")
$corpusPractice = To-EnvPath (Join-Path $InstallDir "corpus\practice.jsonl")

$lines = Get-Content -LiteralPath $template -Encoding utf8
$result = foreach ($line in $lines) {
    switch -Regex ($line) {
        '^__SECRET_KEY__$' { "SECRET_KEY=$secret"; continue }
        '^SECRET_KEY=' { "SECRET_KEY=$secret"; continue }
        '^SESSION_SECRET=' { "SESSION_SECRET=$sessionSecret"; continue }
        '^DATABASE_URL=' { "DATABASE_URL=$dbUrl"; continue }
        '^LICENSE_FILE=' { "LICENSE_FILE=$(To-EnvPath (Join-Path $InstallDir 'license.lic'))"; continue }
        '^STORAGE_DIR=' { "STORAGE_DIR=$(To-EnvPath $casesDir)"; continue }
        '^DOCUMENTS_DIR=' { "DOCUMENTS_DIR=$(To-EnvPath $documentsDir)"; continue }
        '^RUNS_DIR=' { "RUNS_DIR=$(To-EnvPath $runsDir)"; continue }
        '^AUDIT_LOG_PATH=' { "AUDIT_LOG_PATH=$(To-EnvPath (Join-Path $auditDir 'audit.jsonl'))"; continue }
        '^QDRANT_PATH=' { "QDRANT_PATH=$(To-EnvPath $qdrantDir)"; continue }
        '^DEMO_DIR=' { "DEMO_DIR=$(To-EnvPath (Join-Path $InstallDir 'data\demo'))"; continue }
        '^TEMPLATES_DIR=' { "TEMPLATES_DIR=$(To-EnvPath (Join-Path $InstallDir 'data\templates'))"; continue }
        '^FRONTEND_DIR=' { "FRONTEND_DIR=$(To-EnvPath (Join-Path $InstallDir 'frontend'))"; continue }
        '^LAWS_CORPUS_PATH=' { "LAWS_CORPUS_PATH=$corpusLaws"; continue }
        '^PRACTICE_CORPUS_PATH=' { "PRACTICE_CORPUS_PATH=$corpusPractice"; continue }
        default { $line }
    }
}

$utf8 = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllLines($envFile, [string[]]$result, $utf8)

Write-Host "Конфигурация создана: $envFile"
Write-Host "Данные: $dataDirFull"
