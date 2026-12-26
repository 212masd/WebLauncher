@echo off
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "ROOT=%CD%"
set "TASK=WebLauncherServer"
set "PORT=8765"
echo ===== 任务计划 =====
schtasks /Query /TN "%TASK%" /FO LIST 2>nul
if errorlevel 1 echo 未注册任务计划。
echo.
echo ===== Windows 服务 =====
sc query "%TASK%" 2>nul | findstr /I "STATE DISPLAY_NAME"
if errorlevel 1 echo 未注册 Windows 服务。
echo.
echo ===== 端口监听 =====
netstat -ano | findstr ":%PORT% " | findstr LISTENING
if errorlevel 1 echo 端口 %PORT% 未监听。
echo.
echo ===== 接口健康探测 =====
curl -s -m 3 -o nul -w "HTTP=%%{http_code}\n" http://127.0.0.1:%PORT%/login
echo （HTTP=200 表示服务正常；登录页是公开的，不需要账号）
echo.
pause
