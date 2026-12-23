@echo off
rem Double-click to start photoharness. The first run sets it up, which takes a minute or two.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\ph.exe" (
  where py >nul 2>nul
  if errorlevel 1 (
    echo photoharness needs Python 3.11 or newer. Get it from https://www.python.org/downloads/
    pause
    exit /b 1
  )
  echo Setting up photoharness...
  py -3 -m venv .venv || goto failed
  ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
  ".venv\Scripts\python.exe" -m pip install --quiet -e ".[raw]" || ".venv\Scripts\python.exe" -m pip install --quiet -e . || goto failed
)
".venv\Scripts\ph.exe" web
if errorlevel 1 pause
exit /b 0
:failed
echo Setup didn't finish. The message above says why.
pause
exit /b 1
