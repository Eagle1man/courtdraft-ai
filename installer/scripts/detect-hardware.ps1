param(
    [Parameter(Mandatory = $true)][string]$InstallDir
)
$ErrorActionPreference = "Stop"
$python = Join-Path $InstallDir "runtime\python\python.exe"
$script = Join-Path $InstallDir "scripts\hardware_profile.py"
$out = Join-Path $InstallDir "hardware.json"
if (-not (Test-Path $python)) { throw "Нет runtime Python: $python" }
if (-not (Test-Path $script)) { throw "Нет hardware_profile.py: $script" }
try {
    $json = & $python -X utf8 $script --json 2>$null
    if ($LASTEXITCODE -ne 0) { throw "Код $LASTEXITCODE" }
    $text = if ($json -is [array]) { [string]::Join([Environment]::NewLine, $json) } else { [string]$json }
    [System.IO.File]::WriteAllText($out, $text, [System.Text.UTF8Encoding]::new($false))
    Write-Host "Профиль записан: $out"
} catch {
    Write-Host "Не удалось определить железо: $_" -ForegroundColor Yellow
    # Минимальный профиль, чтобы first-run не упал
    $fallback = '{"profile":{"ram_gb":0,"cpu_cores":0,"disk_free_gb":0,"gpu_name":"","vram_gb":0,"has_internet":false},"recommendation":{"fast_model":"qwen2.5:1.5b","quality_model":"qwen2.5:1.5b","api_model":"auto:deepseek-flash","notes":["Не удалось определить железо"]}}'
    [System.IO.File]::WriteAllText($out, $fallback, [System.Text.UTF8Encoding]::new($false))
}