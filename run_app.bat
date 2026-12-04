@echo off
rem Starts the Money tracker app on Windows. Double-click this file.
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Install it from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" on the first screen of the installer.
    pause
    exit /b 1
)

if not exist .venv (
    echo First run: setting up a private Python environment, this takes a minute...
    python -m venv .venv
)
call .venv\Scripts\activate
python -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo Installing the packages failed. Check your internet connection and try again.
    pause
    exit /b 1
)

rem Streamlit asks for an email address the very first time unless this file exists.
if not exist "%USERPROFILE%\.streamlit\credentials.toml" (
    mkdir "%USERPROFILE%\.streamlit" 2>nul
    (echo [general]& echo email = "") > "%USERPROFILE%\.streamlit\credentials.toml"
)

set /p PGPORT=PostgreSQL port (press Enter for 5432, or type 5433 if that is yours): 
if "%PGPORT%"=="" set PGPORT=5432

echo.
echo Opening the app in your browser. Keep this window open while you use it.
echo Close this window to stop the app.
python -m streamlit run app.py
pause
