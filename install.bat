@echo off
setlocal enabledelayedexpansion
echo ^> NIC 2.0 — Windows Setup

:: Python check
where python >nul 2>&1
if errorlevel 1 (
    echo X python not found. Install Python 3.10-3.13 from https://www.python.org/downloads/ and check "Add Python to PATH".
    pause
    exit /b 1
)

for /f "tokens=2 delims=." %%a in ('python --version 2^>^&1') do set MINOR=%%a
if !MINOR! LSS 10 (
    echo X Python 3.10+ required.
    exit /b 1
)

if exist "main.py" if exist "requirements.txt" (
    echo ^> Running inside NIC-2.0 directory.
) else if exist "NIC-2.0" (
    cd NIC-2.0
) else (
    echo ^> Cloning NIC-2.0...
    git clone -q https://github.com/EleshVaishnav/NIC-2.0.git
    cd NIC-2.0
)

if not exist ".venv" (
    echo ^> Creating Python virtual environment...
    python -m venv .venv
)

call .venv\Scripts\activate.bat
python -m pip install --disable-pip-version-check --no-input --upgrade pip -q
echo ^> Installing API-only Python packages...
pip install --disable-pip-version-check --no-input -r requirements.txt -q

where node >nul 2>&1
if errorlevel 1 (
    echo ! Node.js not found. Install Node.js LTS from https://nodejs.org/ to enable WhatsApp Bridge QR linking.
) else (
    if exist "whatsapp_bridge\package.json" (
        echo ^> Installing WhatsApp Bridge dependencies...
        pushd whatsapp_bridge
        call npm install --no-audit --no-fund --silent
        popd
    )
)

if not exist ".env" (
    if exist "env.example" (
        copy env.example .env >nul
    )
    >> .env echo.
    >> .env echo DEFAULT_PROVIDER=gemini
    >> .env echo DEFAULT_COUNTRY_CODE=91
    >> .env echo WA_MIN_COOLDOWN_MS=3000
    >> .env echo WA_MAX_PER_MIN=3
    >> .env echo WA_MAX_PER_DAY=30
    echo ^> .env created. Configure your API key in the NIC 2.0 UI.
)

echo.
echo Setup complete! Double-click "start_windows.bat" to open NIC 2.0.
pause
