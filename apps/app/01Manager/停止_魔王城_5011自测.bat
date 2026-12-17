@echo off
chcp 65001 >nul
title 停止魔王城 5011 自测实例
cd /d "%~dp0"

rem ============================================================
rem  按监听端口 5011 找到进程并结束其进程树（/T 连子进程一起）
rem  只杀监听 5011 的那个 python，绝不碰 5000 / 9987
rem ============================================================

set "FOUND=0"
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":5011 " ^| findstr "LISTENING"') do (
    echo 找到 5011 监听进程 PID=%%a，正在结束进程树...
    taskkill /PID %%a /T /F
    set "FOUND=1"
)
if "%FOUND%"=="0" echo 没有发现监听 5011 的进程，可能已经停了。
echo.
echo 完成。按任意键关闭本窗口...
pause >nul
