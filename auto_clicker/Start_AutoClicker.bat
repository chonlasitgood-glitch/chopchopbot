@echo off
setlocal
cd /d "%~dp0"

if exist "..\.venv\Scripts\pythonw.exe" (
    start "" "..\.venv\Scripts\pythonw.exe" auto_clicker.py
    exit /b 0
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python virtual environment for Auto-Clicker...
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install keyboard
)

start "" ".venv\Scripts\pythonw.exe" auto_clicker.py
