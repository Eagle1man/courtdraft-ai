@echo off
chcp 65001 >nul
title CourtDraft AI - Import Monitor
if "%~1"=="" (
    echo Usage: auto_import_launcher.bat "D:\path\to\export"
    exit /b 1
)
powershell.exe -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0watch_and_import.ps1" -InputPath "%~1"
