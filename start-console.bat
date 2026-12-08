@echo off
cd /d "%~dp0"
title DFR Manager 1.0.34
echo Running DFR Manager 1.0.34 in this window so any error stays on screen.
echo Close this window, or press Ctrl+C, to stop the desk.
echo.

set "PY="
where python >nul 2>&1 && set "PY=python"
if not defined PY (
  where py >nul 2>&1 && set "PY=py -3"
)
if not defined PY (
  echo Python was not found.
  echo Install Python 3 and check "Add python.exe to PATH", then open this file again.
  pause
  exit /b 1
)
echo Using %PY%
set "LOGDIR=%LOCALAPPDATA%\DFR Manager"
if defined DFR_DATA_DIR set "LOGDIR=%DFR_DATA_DIR%"
if exist "%~dp0portable.txt" set "LOGDIR=%~dp0data"
if not exist "%LOGDIR%" mkdir "%LOGDIR%"
echo ---- %date% %time% start-console ---- >> "%LOGDIR%\start.log"
echo Using %PY%>> "%LOGDIR%\start.log"

rem Checks the Python packages, installs any that are missing, and logs to start.log in the data folder.
%PY% check_requirements.py
if errorlevel 1 (
  echo.
  echo Python is missing a package this desk needs, and it could not be installed.
  pause
  exit /b 1
)

%PY% server.py
echo.
echo The desk stopped. If it failed, crash.log in "%LOGDIR%" has the traceback.
pause
exit /b 0
