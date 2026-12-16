@echo off
rem ============================================================
rem  LanSoftCenter - Remove autostart entry
rem ============================================================
set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
if exist "%STARTUP%\LanSoftCenter.vbs" (
  del /f /q "%STARTUP%\LanSoftCenter.vbs"
  echo [OK] Autostart entry removed.
) else (
  echo No autostart entry found.
)
pause
