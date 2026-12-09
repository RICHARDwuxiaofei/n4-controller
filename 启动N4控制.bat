@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [Error] .venv\Scripts\python.exe not found.
    pause
    exit /b 1
)
set "PYTHONUNBUFFERED=1"
".venv\Scripts\python.exe" "%~dp0app.py" %*
if errorlevel 1 pause
