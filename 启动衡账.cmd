@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
set "ROOT_DIR=%ROOT:~0,-1%"
set "LAUNCHER=%ROOT%backend-go\bin\hengzhang.exe"
if not exist "%LAUNCHER%" (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%installer\build-launcher.ps1"
)
if not exist "%LAUNCHER%" (
  echo Launcher not found. Install Go, then run installer\build-launcher.ps1.
  pause
  exit /b 1
)
"%LAUNCHER%" --root "%ROOT_DIR%" %*
if errorlevel 1 pause
