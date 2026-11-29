@echo off
chcp 65001 >nul
setlocal
title 리브셀렉 공구 최저가 감시 - 처음 설치
cd /d "%~dp0"

echo ==========================================================
echo    리브셀렉 공구 최저가 감시  -  처음 설치
echo ==========================================================
echo.
echo 이 창에서 필요한 프로그램을 자동으로 설치합니다.
echo 처음 한 번만 하면 되고 5~15분 정도 걸립니다.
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
echo [문제] 파이썬이 설치되어 있지 않습니다.
echo.
echo   1) 지금 열리는 페이지에서 노란색 Download Python 버튼을 누르세요.
echo   2) 설치 화면 맨 아래 Add python.exe to PATH 를 꼭 체크하세요.
echo   3) 설치가 끝나면 이 파일을 다시 두 번 누르세요.
echo.
start "" https://www.python.org/downloads/
pause
exit /b 1

:have_python
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 goto old_python
echo [확인] 파이썬을 찾았습니다.
%PY% --version
echo.

if exist ".venv\Scripts\python.exe" goto venv_exists
echo [1/4] 전용 작업 폴더 .venv 를 만듭니다.
%PY% -m venv .venv
if errorlevel 1 goto venv_fail
goto venv_ready

:venv_exists
echo [1/4] 전용 작업 폴더가 이미 있어 건너뜁니다.

:venv_ready
call ".venv\Scripts\activate.bat"
echo.
echo [2/4] 설치 도구를 최신으로 바꿉니다.
python -m pip install --upgrade pip --quiet
echo [3/4] 필요한 프로그램을 내려받습니다. 5~10분 걸립니다.
python -m pip install -r requirements.txt
if errorlevel 1 goto pip_fail
echo [4/4] 가격 조회용 브라우저를 내려받습니다. 1~5분 걸립니다.
python -m playwright install chromium
if errorlevel 1 goto pw_fail
echo.
echo ==========================================================
echo   설치가 끝났습니다.
echo   이제 2_프로그램실행.bat 을 두 번 누르세요.
echo ==========================================================
pause
exit /b 0

:old_python
echo [문제] 파이썬 버전이 낮습니다. 3.10 이상이 필요합니다.
echo 지금 열리는 페이지에서 새로 설치한 뒤 이 파일을 다시 실행해 주세요.
start "" https://www.python.org/downloads/
pause
exit /b 1

:venv_fail
echo [문제] .venv 폴더를 만들지 못했습니다.
echo 폴더 경로에 한글/특수문자가 많거나 쓰기 권한이 없을 수 있습니다.
echo 이 폴더를 바탕화면으로 옮긴 뒤 다시 해 보세요.
pause
exit /b 1

:pip_fail
echo [문제] 프로그램 설치에 실패했습니다.
echo 인터넷 연결을 확인하고, 회사나 학교 와이파이가 아닌 집 인터넷으로 다시 시도해 주세요.
echo 계속 안 되면 위에 보이는 빨간 글씨를 캡처해서 리브에게 보내 주세요.
pause
exit /b 1

:pw_fail
echo [문제] 브라우저 설치에 실패했습니다.
echo 인터넷이 잠깐 끊겼을 수 있습니다. 이 파일을 다시 실행하면 이어서 설치합니다.
pause
exit /b 1
