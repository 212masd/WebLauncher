@echo off
rem  WebLauncher - Stop the server listening on TCP 8765
set PORT=8765
echo Stopping WebLauncher on port %PORT% ...
set FOUND=0
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
  echo Killing PID %%a
  taskkill /F /PID %%a >nul 2>&1
  set FOUND=1
)
if "%FOUND%"=="0" echo No listening server found on port %PORT%.
timeout /t 2 >nul
