@echo off
setlocal
chcp 65001 >nul
title AI Command Center
cd /d "%~dp0"
set AICC_SUPERVISED=1
echo Starting AI Command Center...
python main.py --open
:again
if not errorlevel 75 goto done
if errorlevel 76 goto done
echo Restarting AI Command Center...
python main.py
goto again
:done
echo.
pause
