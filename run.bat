@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
  set "PY=py"
) else (
  set "PY=python"
)

%PY% -c "import adlx" >nul 2>nul
if not %errorlevel%==0 (
  echo Installing the official AMD ADLX Python package...
  %PY% -m pip install -r requirements.txt
)

%PY% app.py %*
if errorlevel 1 pause
endlocal
