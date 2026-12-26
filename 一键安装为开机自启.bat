@echo off
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "ROOT=%CD%"
set "TASK=WebLauncherServer"

net session >nul 2>&1
if errorlevel 1 (
  echo [提示] 注册开机自启需要管理员权限，正在请求 UAC...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

echo ============================================================
echo   WebLauncher · 一键安装为开机自启服务
echo ------------------------------------------------------------
echo   安装目录: %ROOT%
echo   触发方式: 当前用户登录时无窗口启动（ONLOGON）
echo ============================================================
echo.

if not exist ".venv\Scripts\pythonw.exe" (
  echo [1/3] 创建虚拟环境 .venv ...
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
if not exist ".venv\Scripts\pythonw.exe" (
  echo [错误] 未能创建 .venv\Scripts\pythonw.exe，请先安装 Python 3.9+ 并勾选 Add to PATH。
  pause
  exit /b 1
)

echo [2/3] 安装依赖 requirements.txt ...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo [错误] 依赖安装失败，请检查网络或 pip 源配置。
  pause
  exit /b 1
)
if not exist "logs" mkdir "logs"

set "PYW=%ROOT%\.venv\Scripts\pythonw.exe"
set "ENTRY=%ROOT%\run.py"
echo [3/3] 注册任务计划 %TASK% ...
schtasks /Create /TN "%TASK%" /TR "\"%PYW%\" \"%ENTRY%\"" /SC ONLOGON /RL HIGHEST /F
if errorlevel 1 (
  echo [错误] 注册失败，请以管理员身份运行本文件后重试。
  pause
  exit /b 1
)
schtasks /Run /TN "%TASK%" >nul 2>&1
echo.
echo [成功] 已设为开机自启，并已立即启动一次（无控制台窗口）。
echo        日志: %ROOT%\logs\server.log
echo        本机: http://127.0.0.1:8765
echo        手机/局域网电脑: http://本机局域网IP:8765
echo.
echo 说明：采用「当前用户登录时」触发而非 SYSTEM 服务，
echo       因为网页启动的软件必须出现在你的登录会话里才看得见。
echo 卸载：双击 开机自启脚本\3_一键卸载.bat
echo.
pause
