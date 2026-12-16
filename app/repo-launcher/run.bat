@echo off
chcp 65001 >nul
cd /d "%~dp0"
title RepoLauncher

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

echo [info] Starting server...
echo.
python app.py
pause
