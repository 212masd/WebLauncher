@echo off
chcp 65001 >nul
title 魔王城·局域网遥控终端 v2.0
cd /d "%~dp0"

rem ============================================================
rem  魔王城·局域网遥控终端 启动器
rem  固定使用 D:\exe\python\python.exe（Python 3.9 + Flask 3.1.3）
rem  不依赖系统 PATH 里那个没有 flask 的沙箱 Python
rem  用法：
rem    双击本文件            -> 用默认端口 5000 启动
rem    启动_魔王城遥控终端.bat 5011   -> 用 5011 端口启动（自测/避让旧服务）
rem ============================================================

set "PYEXE=D:\exe\python\python.exe"
set "PYFILE=%~dp0魔王城局域网遥控终端_全能增强版v2.py"

if not exist "%PYEXE%" (
    echo [魔王城] 找不到解释器：%PYEXE%
    echo 请确认 D:\exe\python\python.exe 存在，或手动修改本 bat 里的 PYEXE。
    pause
    exit /b 1
)
if not exist "%PYFILE%" (
    echo [魔王城] 找不到服务器脚本：%PYFILE%
    pause
    exit /b 1
)

rem 端口：第 1 个参数优先，否则默认 5000
set "PORT=%~1"
if "%PORT%"=="" set "PORT=5000"

echo ============================================================
echo   魔王城·局域网遥控终端 v2.0
echo   解释器 : %PYEXE%
echo   脚本   : %PYFILE%
echo   端口   : %PORT%
echo   手机访问: http://本机局域网IP:%PORT%   （例如 http://192.168.1.3:%PORT%）
echo   关闭本窗口即停止服务；旧版 5000 服务若在运行，请先停掉旧窗口或换端口。
echo ============================================================
echo.

"%PYEXE%" "%PYFILE%" %PORT%

echo.
echo [魔王城] 服务已退出（返回码 %errorlevel%）。按任意键关闭窗口...
pause >nul
