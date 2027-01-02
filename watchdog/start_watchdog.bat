@echo off
chcp 65001 >nul
title UCAgent Watchdog
cd /d %~dp0
python watchdog.py
echo.
echo watchdog 已退出。
pause
