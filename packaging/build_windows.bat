@echo off
setlocal
cd /d "%~dp0\.."

where py >nul 2>nul
if %errorlevel%==0 (
  set "PY=py"
) else (
  set "PY=python"
)

echo Installing build packages...
%PY% -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :fail

echo Running tests...
%PY% packaging\run_tests.py
if errorlevel 1 goto :fail

echo Building dist\PulseTune.exe...
%PY% -m PyInstaller --noconfirm --clean PulseTune.spec
if errorlevel 1 goto :fail

echo Checking the built exe...
dist\PulseTune.exe --version
if errorlevel 1 goto :fail

echo.
echo Done: dist\PulseTune.exe
endlocal
exit /b 0

:fail
echo.
echo Build failed. Read the error above.
endlocal
exit /b 1
