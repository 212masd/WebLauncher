@echo off
chcp 65001 >nul
cd /d "%~dp0"
title RepoLauncher
setlocal enabledelayedexpansion

echo ============================================================
echo  RepoLauncher - Init a folder and push to GitHub via Web UI
echo ============================================================
echo.

python -c "import flask" >nul 2>&1
if errorlevel 1 (
  echo [setup] Installing Flask, please wait...
  python -m pip install -r requirements.txt --index-url https://pypi.org/simple --trusted-host pypi.org --trusted-host files.pythonhosted.org
  if errorlevel 1 (
    echo [error] Failed to install Flask. Check your network.
    pause
    exit /b 1
  )
)

echo [info] Access URLs:
echo   Local:  http://127.0.0.1:8000
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do (
  set "raw=%%a"
  set "ip=!raw: =!"
  if defined ip echo   LAN:    http://!ip!:8000
)
echo.

echo [info] Starting server...
echo.
python app.py
echo.
echo [info] Server has stopped.
pause
