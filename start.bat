@echo off
chcp 65001 >nul
title AI Command Center (Antigravity + Cursor + Qwen)
cd /d "%~dp0"
echo Starting AI Command Center at http://127.0.0.1:8765 ...
python main.py --open
pause
