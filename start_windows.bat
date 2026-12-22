@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Running install.bat first...
    call install.bat
)
echo Starting NIC 2.0 at http://127.0.0.1:8787 ...
.venv\Scripts\python.exe -W ignore main.py web --open
pause
