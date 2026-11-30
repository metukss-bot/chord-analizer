@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 유튜브 다운로더

set "VPY=%~dp0.venv\Scripts\python.exe"
if exist "%VPY%" goto update

echo.
echo  처음 실행입니다. 필요한 프로그램을 설치합니다. 1~3분 걸려요.
echo.
set "PY="
py -3 -c "import tkinter" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import tkinter" >nul 2>nul && set "PY=python"
if not defined PY goto nopython

%PY% -m venv .venv
if errorlevel 1 goto fail

:update
echo  최신 버전 확인 중...
"%VPY%" -m pip install -q --disable-pip-version-check -U "yt-dlp[default]" imageio-ffmpeg deno
if errorlevel 1 (
    "%VPY%" -c "import yt_dlp" >nul 2>nul || goto fail
    echo  업데이트는 실패했지만 기존 버전으로 실행합니다.
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0yt_downloader.py"
exit /b 0

:nopython
echo.
echo  [안내] 파이썬이 설치되어 있지 않습니다.
echo  1. 지금 열리는 파이썬 홈페이지에서 Download Python 버튼을 눌러 설치하세요.
echo  2. 설치 첫 화면 아래쪽 "Add python.exe to PATH" 에 꼭 체크하세요.
echo  3. 설치가 끝나면 이 파일을 다시 더블클릭하세요.
echo.
start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1

:fail
echo.
echo  [오류] 설치 중 문제가 생겼습니다. 인터넷 연결을 확인하고 다시 실행해 주세요.
echo  계속 안 되면 이 창 내용을 캡처해서 알려주세요.
echo.
pause
exit /b 1
