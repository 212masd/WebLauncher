@echo off
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "ROOT=%CD%"
set "TASK=WebLauncherServer"
set "PYW="
if exist "%ROOT%\.venv\Scripts\pythonw.exe" set "PYW=%ROOT%\.venv\Scripts\pythonw.exe"
if not defined PYW if defined WEBLAUNCHER_PYW set "PYW=%WEBLAUNCHER_PYW%"
if not defined PYW (
  for /f "usebackq delims=" %%i in (`where pythonw 2^>nul`) do (
    if not defined PYW set "PYW=%%i"
  )
)
if not defined PYW (
  for /f "usebackq delims=" %%i in (`python -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul`) do set "PYW=%%i"
)
if not defined PYW (
  echo [错误] 找不到 pythonw.exe。请确认 %ROOT%\.venv\Scripts\pythonw.exe 存在，或设环境变量 WEBLAUNCHER_PYW 指向它。
  pause
  exit /b 1
)
set "ENTRY=%ROOT%\run.py"
set "PORT=8765"

echo ============================================================
echo   注册「开机自启 + 无窗口后台运行」（Windows 任务计划程序）
echo ------------------------------------------------------------
echo   任务名  : %TASK%
echo   解释器  : %PYW%
echo   入口文件: %ENTRY%
echo   触发方式: 当前用户登录时（ONLOGON）
echo   监听端口: %PORT%
echo ============================================================
echo.
echo 说明：WebLauncher 会在网页上启动本机软件，必须运行在你的登录会话里，
echo       否则被启动的软件会出现在 SYSTEM 会话（看不见、点不到）。
echo       所以这里用 ONLOGON（当前用户登录触发），不是 ONSTART + SYSTEM。
echo.
schtasks /Create /TN "%TASK%" /TR "\"%PYW%\" \"%ENTRY%\"" /SC ONLOGON /RL HIGHEST /F
if errorlevel 1 (
  echo [错误] 注册失败。请右键本文件「以管理员身份运行」后重试。
  pause
  exit /b 1
)
schtasks /Run /TN "%TASK%"
echo.
echo [成功] 已注册为开机自启，并已立即启动一次。
echo         不会弹出窗口；日志在 logs\server.log
echo         本机访问 http://127.0.0.1:%PORT%
echo.
echo 提示：本脚本只新增任务计划，不改动项目里任何原有文件。
pause
