@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.cmd first.
  pause
  exit /b 1
)
set "QT_PLUGIN_PATH="
set "QT_QPA_PLATFORM_PLUGIN_PATH="
".venv\Scripts\python.exe" -B -s -E -X utf8 "Studio\main.py" %*
if errorlevel 1 (
  echo Startup failed. Check the terminal output and the runtime logs.
  pause
  exit /b 1
)
