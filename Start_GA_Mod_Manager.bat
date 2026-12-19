@echo off
setlocal
set "PY="
python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY (py -3 -c "import sys" >nul 2>nul && set "PY=py")
if not defined PY for /d %%D in ("%LocalAppData%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
if not defined PY (
  echo GA Mod Manager needs Python. Install it from python.org and tick "Add python.exe to PATH".
  start https://www.python.org/downloads/
  pause
  exit /b 1
)
start "GA Mod Manager v1.0.3" /min cmd /c ""%PY%" "%~dp0app.py" || pause"
