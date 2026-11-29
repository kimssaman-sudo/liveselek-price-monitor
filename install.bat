@echo off
REM Same as 1_처음설치.bat - use this if Korean file names look broken after unzipping.
chcp 65001 >nul
setlocal
title LiveSelek price monitor - first install
cd /d "%~dp0"

echo ==========================================================
echo    LiveSelek price monitor  -  first install
echo ==========================================================
echo This will install what the program needs. About 5-15 minutes.
echo.

set "PY="
py -3 --version >nul 2>nul
if errorlevel 1 goto try_python
set "PY=py -3"
goto have_python

:try_python
python --version >nul 2>nul
if errorlevel 1 goto no_python
set "PY=python"
goto have_python

:no_python
echo [PROBLEM] Python is not installed.
echo Download Python 3.10 or newer from the page that just opened.
echo IMPORTANT: tick "Add python.exe to PATH" at the bottom of the installer.
echo Then run this file again.
start "" https://www.python.org/downloads/
pause
exit /b 1

:have_python
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 goto old_python
echo [OK] Python found.
%PY% --version
echo.

if exist ".venv\Scripts\python.exe" goto venv_exists
echo [1/4] Creating the local environment .venv
%PY% -m venv .venv
if errorlevel 1 goto venv_fail
goto venv_ready

:venv_exists
echo [1/4] .venv already exists - skipping.

:venv_ready
call ".venv\Scripts\activate.bat"
echo.
echo [2/4] Upgrading pip
python -m pip install --upgrade pip --quiet
echo [3/4] Installing packages - 5 to 10 minutes
python -m pip install -r requirements.txt
if errorlevel 1 goto pip_fail
echo [4/4] Downloading the browser used for price lookups
python -m playwright install chromium
if errorlevel 1 goto pw_fail
echo.
echo ==========================================================
echo   Install finished. Now run 2_프로그램실행.bat or run.bat
echo ==========================================================
pause
exit /b 0

:old_python
echo [PROBLEM] Python is too old. Version 3.10 or newer is required.
start "" https://www.python.org/downloads/
pause
exit /b 1

:venv_fail
echo [PROBLEM] Could not create .venv
echo Try moving this folder to the Desktop and run again.
pause
exit /b 1

:pip_fail
echo [PROBLEM] Package install failed.
echo Check your internet connection, then run this file again.
pause
exit /b 1

:pw_fail
echo [PROBLEM] Browser download failed. Run this file again to resume.
pause
exit /b 1
