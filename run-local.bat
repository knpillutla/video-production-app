@echo off
where pwsh >nul 2>nul
if %errorlevel% equ 0 (pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-local.ps1" %*) else (echo PowerShell 7 is required. Install it, or run docker compose up -d --build. & exit /b 1)
