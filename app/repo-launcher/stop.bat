@echo off
chcp 65001 >nul
title RepoLauncher - Stop Server
setlocal enabledelayedexpansion

echo ============================================================
echo  RepoLauncher - Stop Server
echo ============================================================
echo.

set "PORT=8000"
set "found=0"

for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%PORT%" ^| findstr "LISTENING"') do (
  set "pid=%%a"
  if defined pid (
    if not "!pid!"=="0" (
      tasklist /FI "PID eq !pid!" /NH 2>nul | findstr /i "python" >nul
      if !errorlevel! equ 0 (
        echo [info] Stopping RepoLauncher process PID !pid! ...
        taskkill /PID !pid! /F >nul 2>&1
        if !errorlevel! equ 0 (
          echo [ok]   Server stopped.
          set "found=1"
        ) else (
          echo [warn] Failed to stop PID !pid!. Try running as administrator.
        )
      ) else (
        echo [warn] PID !pid! is not a Python process, skipped.
      )
    )
  )
)

if "!found!"=="0" echo [info] No RepoLauncher service found on port %PORT%.

echo.
pause
