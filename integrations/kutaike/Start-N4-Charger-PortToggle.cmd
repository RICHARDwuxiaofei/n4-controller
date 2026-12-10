@echo off
setlocal
cd /d "%~dp0"
"..\..\.venv\Scripts\pythonw.exe" -B "%~dp0n4_charger.py" --charger-live --charger-port-toggle --charger-page --gui
