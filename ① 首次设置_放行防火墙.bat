@echo off
rem ============================================================
rem  LanSoftCenter - Add Windows Firewall inbound rule for TCP 8765
rem  Double-click this file, then click "Yes" on the UAC prompt.
rem  The rule applies to all network profiles so it also works
rem  if Windows marks your Wi-Fi as "Public". The web app itself
rem  still only accepts private LAN IPs and requires a password.
rem ============================================================
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Requesting administrator privileges...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

set PORT=8765
set RULENAME=LanSoftCenter_%PORT%

echo Current active network category:
powershell -NoProfile -Command "Get-NetConnectionProfile | Select-Object Name,InterfaceAlias,NetworkCategory | Format-Table -AutoSize"
echo.
echo Adding firewall rule "%RULENAME%" for TCP %PORT% (all profiles)...
netsh advfirewall firewall delete rule name="%RULENAME%" >nul 2>&1
netsh advfirewall firewall add rule name="%RULENAME%" dir=in action=allow protocol=TCP localport=%PORT% profile=any

if %errorlevel%==0 (
  echo.
  echo [OK] Firewall rule added.
  echo      On your phone / tablet / another PC connected to the SAME Wi-Fi, open:
  echo.
  echo        http://192.168.1.3:%PORT%
  echo.
  echo      (If that IP does not work, try the other one shown in the server window.)
) else (
  echo.
  echo [FAILED] Could not add the rule. When the server starts, Windows may show
  echo          a firewall popup - tick "Private networks" and click "Allow access".
)
echo.
pause
