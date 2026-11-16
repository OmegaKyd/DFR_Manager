@echo off
cd /d "%~dp0"
rem NEW-30: a clean Quit (the desk finishes its work and closes the database), same as the Quit button.
set "PY=python"
where python >nul 2>&1 || set "PY=py -3"
%PY% server.py --stop
exit
