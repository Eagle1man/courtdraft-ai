param(
    [Parameter(Mandatory = $true)][string]$InstallDir
)
$serviceExe = Join-Path $InstallDir "vendor\pomoshnik-service.exe"
if (Test-Path $serviceExe) {
    & $serviceExe stop 2>$null
    & $serviceExe uninstall 2>$null
}
