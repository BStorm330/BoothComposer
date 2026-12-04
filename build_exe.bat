@echo off
setlocal
cd /d "%~dp0"
title Building Booth Composer

rem  build_exe.bat          -> single file:  dist\BoothComposer.exe
rem  build_exe.bat folder   -> faster-starting folder build: dist\BoothComposer\BoothComposer.exe
set "MODE=--onefile"
set "OUT=dist"
if /i "%~1"=="folder" (
  set "MODE=--onedir"
  set "OUT=dist\BoothComposer"
)

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo.
  echo  Python 3.10 or newer is needed to build the app.
  echo  Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  %PY% -m venv .venv || goto :fail
)
set "VPY=.venv\Scripts\python.exe"

echo Installing PySide6 and PyInstaller...
"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -r requirements.txt pyinstaller || goto :fail

echo Building...
"%VPY%" -m PyInstaller --noconfirm --clean --windowed %MODE% ^
  --name "BoothComposer" ^
  --icon "assets\app.ico" ^
  --add-data "assets;assets" ^
  main.py || goto :fail

copy /y layouts.json "%OUT%\" >nul

echo Running the built-in self-test...
start "" /wait "%OUT%\BoothComposer.exe" --smoke-test "%TEMP%\booth_smoke.log"
if errorlevel 1 (
  type "%TEMP%\booth_smoke.log"
  echo.
  echo  The self-test FAILED - see above.
  pause
  exit /b 1
)
echo  Self-test passed.

echo.
echo  Done.  The app is in: %CD%\%OUT%
echo  layouts.json sits next to the .exe - edit it to change zones.
echo.
explorer "%OUT%"
pause
exit /b 0

:fail
echo.
echo  Build failed - see the messages above.
pause
exit /b 1
