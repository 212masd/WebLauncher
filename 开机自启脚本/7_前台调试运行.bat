@echo off
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "ROOT=%CD%"
set "TASK=WebLauncherServer"
set "ENTRY=%ROOT%\run.py"
set "PYDBG="
if exist "%ROOT%\.venv\Scripts\python.exe" set "PYDBG=%ROOT%\.venv\Scripts\python.exe"
if not defined PYDBG (
  for /f "usebackq delims=" %%i in (`where python 2^>nul`) do if not defined PYDBG set "PYDBG=%%i"
)
if not defined PYDBG (
  echo [错误] 找不到 python.exe，请先运行项目里的「启动软件中心.bat」建好 .venv。
  pause
  exit /b 1
)
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
echo ============================================================
echo   前台调试运行（有窗口，方便看日志）
echo   解释器: %PYDBG%
echo   入口  : %ENTRY%
echo ============================================================
echo.
"%PYDBG%" "%ENTRY%"
pause
