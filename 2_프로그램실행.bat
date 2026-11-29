@echo off
chcp 65001 >nul
setlocal
title 리브셀렉 공구 최저가 감시
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" goto not_installed

call ".venv\Scripts\activate.bat"
echo ==========================================================
echo    리브셀렉 공구 최저가 감시를 시작합니다.
echo    잠시 뒤 브라우저가 자동으로 열립니다.
echo    이 검은 창을 닫으면 자동 감시가 멈춥니다. 최소화해 두세요.
echo ==========================================================
echo.
python -m streamlit run app.py --server.port 8501 --server.headless false --browser.gatherUsageStats false
echo.
echo 프로그램이 종료되었습니다. 이 창을 닫아도 됩니다.
pause
exit /b 0

:not_installed
echo [안내] 아직 설치가 되어 있지 않습니다.
echo 먼저 1_처음설치.bat 을 두 번 눌러 주세요.
pause
exit /b 1
