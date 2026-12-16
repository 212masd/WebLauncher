@echo off
rem ============================================================
rem  LanSoftCenter - Start the LAN software launcher (console)
rem  Double-click to run. Keep this window open while using it.
rem ============================================================
title LanSoftCenter - LAN Software Launcher
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

where py >nul 2>nul
if %errorlevel%==0 (
  py -3 server.py %*
  goto :end
)
where python >nul 2>nul
if %errorlevel%==0 (
  python server.py %*
  goto :end
)
echo [ERROR] Python was not found. Please install Python 3.8+ and tick "Add to PATH".
echo Download: https://www.python.org/downloads/
pause
exit /b 1

:end
echo.
echo ============================================================
echo  Server stopped. Press any key to close this window.
echo ============================================================
pause >nul
