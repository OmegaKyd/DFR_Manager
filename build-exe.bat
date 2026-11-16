@echo off
cd /d "%~dp0"

set "PY="
where python >nul 2>&1 && set "PY=python"
if not defined PY (
  where py >nul 2>&1 && set "PY=py -3"
)
if not defined PY (
  echo Python was not found.
  echo Install Python 3, check "Add python.exe to PATH", then run this file again.
  pause
  exit /b 1
)

echo Using %PY%
%PY% -m pip install --upgrade pip pyinstaller -r requirements.txt
if errorlevel 1 (
  echo.
  echo Could not install the build tools.
  pause
  exit /b 1
)

echo.
echo Building DFR Manager.exe. This can take a few minutes.
%PY% -m PyInstaller --noconfirm --clean "DFR-Manager.spec"
if errorlevel 1 (
  echo.
  echo Build failed. The messages above show the reason.
  pause
  exit /b 1
)

echo.
echo Built: dist\DFR Manager.exe
echo Copy that file anywhere (Desktop or Program Files). Cases and settings stay in %%LOCALAPPDATA%%\DFR Manager.
echo tools\build_update.py makes a .dfrupdate package from it for Settings ^> About ^> Install update from file.
echo.
pause
exit /b 0
