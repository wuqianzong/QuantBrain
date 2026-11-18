@echo off
rem Windows launcher for the QuantBrain LIVE console. Double-click to start.
rem Same behaviour as "Start QuantBrain Live.command" on macOS.
setlocal
title QuantBrain LIVE
cd /d "%~dp0"
set "PYTHONUTF8=1"
call "%~dp0ops\windows\find-python.cmd"
if not defined QB_PYTHON (
  echo Python was not found. Follow docs\operations\windows-native-deployment.md to install it.
  pause
  exit /b 1
)
"%QB_PYTHON%" -m quantbrain.services.console_launcher live
if errorlevel 1 pause
