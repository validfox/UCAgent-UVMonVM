@echo off
chcp 65001 >nul
title UCAgent Watchdog
cd /d %~dp0
where python >nul 2>nul || (echo [ERROR] python not found in PATH & pause & exit /b 1)
python watchdog.py %*
echo.
echo watchdog exited.
pause
