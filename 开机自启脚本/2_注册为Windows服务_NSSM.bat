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

echo ============================================================
echo   注册为真正的 Windows 服务（需要 nssm.exe）
echo ------------------------------------------------------------
echo   服务名  : %TASK%
echo   解释器  : %PYW%
echo   入口文件: %ENTRY%
echo ============================================================
echo.
echo [重要提醒] WebLauncher 会在网页上启动本机软件。服务方式跑在
echo   SYSTEM 会话里，被启动的软件你看不见也点不到。
echo   日常建议用「1_一键注册开机自启.bat」；只有确实需要无人值守后台时才用本脚本。
echo.
set "NSSM="
for /f "usebackq delims=" %%i in (`where nssm 2^>nul`) do if not defined NSSM set "NSSM=%%i"
if not defined NSSM (
  if exist "%ROOT%\scripts\nssm.exe" set "NSSM=%ROOT%\scripts\nssm.exe"
)
if not defined NSSM (
  if exist "%ROOT%\开机自启脚本\nssm.exe" set "NSSM=%ROOT%\开机自启脚本\nssm.exe"
)
if not defined NSSM (
  echo [错误] 没有找到 nssm.exe。
  echo 用法：到 https://nssm.cc/download 下载，把 nssm.exe 放进「开机自启脚本」文件夹，再运行本脚本。
  echo 不想装第三方工具的话，用「1_一键注册开机自启.bat」即可，同样无窗口。
  pause
  exit /b 1
)
"%NSSM%" install "%TASK%" "%PYW%" "%ENTRY%"
if errorlevel 1 (
  echo [错误] 安装服务失败，请右键「以管理员身份运行」后重试。
  pause
  exit /b 1
)
"%NSSM%" set "%TASK%" AppDirectory "%ROOT%"
"%NSSM%" set "%TASK%" Start SERVICE_AUTO_START
"%NSSM%" set "%TASK%" AppStdout "%ROOT%\logs\service.out.log"
"%NSSM%" set "%TASK%" AppStderr "%ROOT%\logs\service.err.log"
"%NSSM%" start "%TASK%"
echo.
echo [成功] Windows 服务已安装并启动（开机自动运行，无窗口）。
pause
