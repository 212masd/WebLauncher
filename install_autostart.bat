@echo off
rem ============================================================
rem  LanSoftCenter - Install autostart (start hidden at login)
rem  Copies start_hidden.vbs into the current user's Startup folder.
rem ============================================================
set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
copy /y "%~dp0start_hidden.vbs" "%STARTUP%\LanSoftCenter.vbs" >nul
if %errorlevel%==0 (
  echo [OK] LanSoftCenter will start silently after you log in.
  echo      Startup entry: %STARTUP%\LanSoftCenter.vbs
) else (
  echo [FAILED] Could not copy the autostart entry.
)
pause
