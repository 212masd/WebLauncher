@echo off
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "ROOT=%CD%"
set "TASK=WebLauncherServer"
echo ============================================================
echo   卸载：同时移除「任务计划」与「Windows 服务」两种注册
echo   （只删注册项，不删项目任何文件、不删日志）
echo ============================================================
echo.
schtasks /Delete /TN "%TASK%" /F 2>nul
if errorlevel 1 (echo [信息] 没有找到任务计划，跳过。) else (echo [成功] 已删除任务计划。)
net stop "%TASK%" >nul 2>&1
sc delete "%TASK%" >nul 2>&1
echo [完成] 若曾安装 NSSM 服务，已尝试停止并删除。
echo         日志文件仍保留在 logs 文件夹。
echo.
echo 备注：项目根目录原有的 install_autostart.bat 会往「启动」文件夹放
echo       LanSoftCenter.vbs，那套不属于本脚本管理，需要的话请手动删除。
pause
