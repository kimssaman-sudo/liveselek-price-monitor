@echo off
REM Same as 2_프로그램실행.bat - use this if Korean file names look broken after unzipping.
chcp 65001 >nul
setlocal
title LiveSelek price monitor
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" goto not_installed

call ".venv\Scripts\activate.bat"
echo ==========================================================
echo    Starting the LiveSelek price monitor.
echo    A browser window will open in a few seconds.
echo    Keep this black window open - closing it stops auto checks.
echo ==========================================================
echo.
python -m streamlit run app.py --server.port 8501 --server.headless false --browser.gatherUsageStats false
echo.
echo Program stopped. You can close this window.
pause
exit /b 0

:not_installed
echo [INFO] Not installed yet. Run install.bat or 1_처음설치.bat first.
pause
exit /b 1
