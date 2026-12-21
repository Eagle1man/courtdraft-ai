@echo off
setlocal
set "ROOT=%~dp0.."
set "PYTHONPATH=%ROOT%\backend"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not exist "%ROOT%\.env" (
  REM Russian message via PowerShell (-EncodedCommand): ASCII-safe .cmd, readable on CP866 and UTF-8 consoles.
  powershell -NoProfile -ExecutionPolicy Bypass -EncodedCommand VwByAGkAdABlAC0ASABvAHMAdAAgACcAHQQ1BCAAPQQwBDkENAQ1BD0EIABEBDAEOQQ7BCAALgBlAG4AdgAuACAAIQQ9BDAERwQwBDsEMAQgADcEMAQ/BEMEQQRCBDgEQgQ1BCAAIgBTAGUAdAB1AHAAIABtAG8AZABlAGwAcwAiAC4AJwA=
  pause
  exit /b 2
)
start "" http://127.0.0.1:8080/app
"%ROOT%\runtime\python\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8080
pause