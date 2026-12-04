@echo off
rem Author: Jacob Wills-Brennan
rem Double-click to set up and start Timberwick Support at http://localhost:8000 (Windows).
rem The work is done by scripts\easystart.py; this file only finds Python 3.12 or newer.
setlocal
cd /d "%~dp0"
title Timberwick Support

set "PY="
call :try_python py -3.13
call :try_python py -3.12
call :try_python py -3
call :try_python python
call :try_python python3

if not defined PY (
    echo.
    echo Python 3.12 or newer was not found.
    echo.
    echo 1. Download Python from https://www.python.org/downloads/
    echo 2. In the installer, tick "Add python.exe to PATH".
    echo 3. Double-click easystart.bat again.
    echo.
    pause
    exit /b 1
)

%PY% scripts\easystart.py %*
if errorlevel 1 (
    echo.
    echo Timberwick Support stopped with an error. See the messages above.
    pause
    exit /b 1
)
exit /b 0

:try_python
if defined PY exit /b 0
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=%*"
exit /b 0
