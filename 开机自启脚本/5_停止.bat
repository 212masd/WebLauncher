@echo off
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "ROOT=%CD%"
set "TASK=WebLauncherServer"
set "PORT=8765"
schtasks /End /TN "%TASK%" >nul 2>&1
if not errorlevel 1 echo [成功] 已停止任务计划里的进程。
net stop "%TASK%" >nul 2>&1
if not errorlevel 1 echo [成功] 已停止 Windows 服务。
echo.
echo 再按端口 %PORT% 兜底检查一次（防止任务没注册但进程还在）...
set "FOUND=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
  echo 发现监听进程 PID %%a，尝试结束...
  taskkill /F /PID %%a >nul 2>&1
  set "FOUND=1"
)
if "%FOUND%"=="0" echo 端口 %PORT% 没有残留监听。
echo [完成]
pause
