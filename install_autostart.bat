@echo off
chcp 936 >nul
rem ============================================================
rem  LanSoftCenter - Install autostart (start hidden at login)
rem  Portable: generates a Startup launcher pointing to THIS folder.
rem ============================================================
cd /d "%~dp0"
set "ROOT=%CD%"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "PYW=%ROOT%\.venv\Scripts\pythonw.exe"
if not exist "%PYW%" set "PYW=pyw.exe"
> "%STARTUP%\LanSoftCenter.vbs" echo Set ws = CreateObject("Wscript.Shell")
>>"%STARTUP%\LanSoftCenter.vbs" echo ws.CurrentDirectory = "%ROOT%"
>>"%STARTUP%\LanSoftCenter.vbs" echo ws.Run """%PYW%"" ""%ROOT%\run.py""", 0, False
if errorlevel 1 (
  echo [FAILED] Could not create the autostart entry.
) else (
  echo [OK] LanSoftCenter will start silently after you log in.
  echo      Startup entry: %STARTUP%\LanSoftCenter.vbs
  echo      Target: %ROOT%\run.py
)
pause
