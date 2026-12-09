@echo off
cd /d "%~dp0"
chcp 65001 >nul
title mini-agent - window 1
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set "PYTHONPATH=%~dp0src"
set "PY=D:\anaconda3\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m miniagent.cli --user alice --session w1 %*
echo.
pause
