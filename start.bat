@echo off
title DFR Manager 1.0.23
cd /d "%~dp0"
rem NEW-30: data and logs live in %LOCALAPPDATA%\DFR Manager (or data\ here when portable.txt exists).
set "LOGDIR=%LOCALAPPDATA%\DFR Manager"
if defined DFR_DATA_DIR set "LOGDIR=%DFR_DATA_DIR%"
if exist "%~dp0portable.txt" set "LOGDIR=%~dp0data"
if not exist "%LOGDIR%" mkdir "%LOGDIR%"
set "LOG=%LOGDIR%\start.log"
echo ---- %date% %time% ---- >> "%LOG%"

set "PY="
where python >nul 2>&1 && set "PY=python"
if not defined PY (
  where py >nul 2>&1 && set "PY=py -3"
)
if not defined PY (
  echo Python was not found.
  echo Install Python 3 and check "Add python.exe to PATH", then open this file again.
  echo Python was not found.>> "%LOG%"
  pause
  exit /b 1
)

echo Using %PY%>> "%LOG%"
rem Checks the Python packages, installs any that are missing, and logs to start.log in the data folder.
%PY% check_requirements.py
if errorlevel 1 (
  echo.
  echo Python is missing a package this desk needs, and it could not be installed.
  echo The messages above and "%LOG%" have the details.
  echo.
  pause
  exit /b 1
)
set "DFR_REQS_CHECKED=1"

rem A desk that is already running is simply shown again (no second copy, nothing is killed).
%PY% server.py --check >> "%LOG%" 2>&1
if errorlevel 1 (
  echo.
  echo The desk failed its startup check. "%LOG%" and crash.log in the same folder have the reason.
  echo.
  type "%LOG%"
  if exist "%LOGDIR%\crash.log" type "%LOGDIR%\crash.log"
  pause
  exit /b 1
)

wscript //nologo "%~dp0start-hidden.vbs"
echo Desk started. This window can close.>> "%LOG%"
exit /b 0
