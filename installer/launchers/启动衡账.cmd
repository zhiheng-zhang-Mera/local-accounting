@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if exist "%ROOT%hengzhang.exe" (
  "%ROOT%hengzhang.exe" %*
) else (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%installer\start.ps1" %*
)
if errorlevel 1 pause
