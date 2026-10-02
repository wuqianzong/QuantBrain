@echo off
rem Windows launcher for the QuantBrain Telegram assistant. Double-click to start.
rem Keep this window open; press Control-C to stop the assistant.
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
call "%~dp0ops\windows\find-python.cmd"
if not defined QB_PYTHON (
  echo Python was not found. Follow docs\operations\windows-native-deployment.md to install it.
  pause
  exit /b 1
)
if not exist "agent\assistant\.gemini_keys" (
  echo agent\assistant\.gemini_keys is missing ^(one Gemini API key per line^).
  pause
  exit /b 1
)
echo Starting the QuantBrain Telegram assistant...
echo Message @QuantBrainAlertBot in Telegram to talk to it.
echo Keep this window open. Press Control-C here to stop it.
"%QB_PYTHON%" -m agent.assistant quota
"%QB_PYTHON%" -m agent.assistant run
if errorlevel 1 (
  echo.
  echo The assistant stopped. If it says another assistant is already running, it is fine:
  echo only one copy can run at a time.
  pause
)
