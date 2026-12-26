@echo off
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "ROOT=%CD%"
set "TASK=WebLauncherServer"
set "PORT=8765"
schtasks /Run /TN "%TASK%" >nul 2>&1
if not errorlevel 1 (
  echo [成功] 已通过任务计划启动（无窗口）。
  goto :end
)
net start "%TASK%" >nul 2>&1
if not errorlevel 1 (
  echo [成功] 已启动 Windows 服务（无窗口）。
  goto :end
)
echo [错误] 启动失败：尚未注册，或需要管理员权限。请先运行「1」或「2」。
:end
echo 端口：http://127.0.0.1:%PORT%
echo 日志：logs\server.log
pause
