@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ================================================
echo   edu-tutor  one-click install
echo   (this window stays open when it finishes)
echo ================================================
echo.

set "PY="
for %%c in (py python python3) do (
  if not defined PY (
    where %%c >nul 2>nul
    if not errorlevel 1 set "PY=%%c"
  )
)

if not defined PY (
  echo [STOP] Python 3 not found.
  echo        Install Python 3 from https://www.python.org/downloads/
  echo        and tick "Add python.exe to PATH", then run this file again.
  echo.
  pause
  exit /b 1
)

echo Using Python: %PY%
echo.
%PY% "scripts\install.py" %*

echo.
echo ================================================
echo   Finished. Read the report above.
echo   This step installs the system skeleton only.
echo   Still do: six windows, five teaching cron jobs,
echo   weekly backup W, acceptance and recovery drill.
echo ================================================
pause
