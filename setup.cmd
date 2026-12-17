@echo off
setlocal
cd /d "%~dp0"
if not defined MATTE_STUDIO_HOME set "MATTE_STUDIO_HOME=%CD%\data"
set "UV_CACHE_DIR=%MATTE_STUDIO_HOME%\cache\uv"
set "UV_PYTHON_INSTALL_DIR=%MATTE_STUDIO_HOME%\cache\python"
set "TEMP=%MATTE_STUDIO_HOME%\temp"
set "TMP=%TEMP%"
if not exist "%TEMP%" mkdir "%TEMP%"
for %%t in (uv git curl.exe) do (
  where %%t >nul 2>nul
  if errorlevel 1 (
    echo Missing %%t. See README.md.
    exit /b 1
  )
)
if not exist ".venv\Scripts\python.exe" (
  uv venv --python 3.11 .venv
  if errorlevel 1 exit /b 1
)
set "PY=.venv\Scripts\python.exe"
uv pip install --python "%PY%" torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 exit /b 1
uv pip install --python "%PY%" -r requirements.txt
if errorlevel 1 exit /b 1
uv pip check --python "%PY%"
if errorlevel 1 exit /b 1
"%PY%" -B -s -E -X utf8 tools\setup_models.py %*
if errorlevel 1 exit /b 1
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if exist "%CSC%" if not exist "MatteStudio.exe" (
  "%CSC%" /nologo /target:winexe /reference:System.Windows.Forms.dll /win32icon:Studio\studio.ico /out:MatteStudio.exe Studio\Launcher.cs
)
echo Setup complete. Run start.cmd to open Matte Studio.
