@echo off
rem  WebLauncher - Start (console). Logic now lives in run.py (Python).
title WebLauncher - LAN Software Launcher
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

if not exist ".venv\Scripts\python.exe" (
  echo [Setup] Creating virtual environment and installing dependencies...
  rem  Prefer "py -3" (latest installed Python); fall back to "python".
  py -3 -m venv .venv 2>nul || python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
)
".venv\Scripts\python.exe" run.py %*
pause
