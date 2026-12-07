@echo off
setlocal
cd /d "%~dp0"
rem Runs Booth Composer from source (first run sets up a local Python environment).
if exist ".venv\Scripts\pythonw.exe" goto :check

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
echo First run: setting up Python environment...
%PY% -m venv .venv || goto :fail
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail

:check
rem Older set-ups predate video/batch support: install anything new in requirements.txt.
".venv\Scripts\python.exe" -c "import PySide6, av, PIL, numpy, cv2, pillow_heif" >nul 2>nul
if errorlevel 1 (
  echo Installing new requirements...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
)

:run
start "" ".venv\Scripts\pythonw.exe" main.py %*
exit /b 0

:fail
echo Setup failed - is Python 3.10+ installed and on PATH?
pause
exit /b 1
