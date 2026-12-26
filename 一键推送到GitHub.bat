@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   WebLauncher 一键推送到 GitHub (origin main)
echo ============================================================
echo.

echo [CHECK] 当前分支与最近提交：
git log -1 --oneline
echo.

for %%P in (7890 7897 11289 10809 1080) do (
  echo [TRY] 代理 127.0.0.1:%%P ...
  git -c http.proxy=http://127.0.0.1:%%P push origin main
  if not errorlevel 1 goto SUCCESS
  echo.
)

echo [TRY] 直连 ...
git -c http.proxy= push origin main
if not errorlevel 1 goto SUCCESS

echo.
echo [FAILED] 所有通道均推送失败。
echo   请检查 FlClash 等代理软件是否已启动并选用可用节点，
echo   然后再双击本脚本重试。本地提交已保存，不会丢失。
echo.
pause
exit /b 1

:SUCCESS
echo.
echo [OK] 已成功推送到 origin/main
git status -sb
echo.
pause
