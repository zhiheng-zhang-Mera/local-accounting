@echo off
chcp 65001 >nul
setlocal
"%~dp0hengzhang.exe" %*
if errorlevel 1 pause
