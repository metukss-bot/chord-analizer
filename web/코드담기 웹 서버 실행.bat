@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 코드담기 웹 서버 (이 창을 닫으면 꺼집니다)

rem 가상환경은 한글이 없는 경로(AppData\Local)에 만듭니다. 한글 폴더에서 pip 설치가 깨지는 문제 방지.
set "HOME_DIR=%LOCALAPPDATA%\ChordDamgi"
set "VENV=%HOME_DIR%\venv"
set "VPY=%VENV%\Scripts\python.exe"
set "TRIED_RECREATE="
set "PIP=-m pip install -q --disable-pip-version-check"

if exist "%VPY%" goto checkpip

:create
echo.
echo  처음 한 번만 필요한 프로그램을 설치합니다. 인터넷 속도에 따라 5~10분 걸려요.
echo.
set "PY="
py -3 -c "import tkinter" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import tkinter" >nul 2>nul && set "PY=python"
if not defined PY goto nopython
if exist "%VENV%" rmdir /s /q "%VENV%"
%PY% -m venv "%VENV%"
if not exist "%VPY%" goto fail

:checkpip
"%VPY%" -m pip --version >nul 2>nul && goto basics
echo  pip 준비 중...
"%VPY%" -m ensurepip --upgrade >nul 2>nul
"%VPY%" -m pip --version >nul 2>nul && goto basics
echo  pip 를 인터넷에서 받아 설치합니다...
"%VPY%" -c "import urllib.request,os;urllib.request.urlretrieve('https://bootstrap.pypa.io/get-pip.py',os.path.join(os.environ['TEMP'],'get-pip.py'))"
"%VPY%" "%TEMP%\get-pip.py" -q
"%VPY%" -m pip --version >nul 2>nul && goto basics
if defined TRIED_RECREATE goto fail
set "TRIED_RECREATE=1"
goto create

:basics
rem 코드 분석과 재생에 필요한 것 (처음 한 번만)
"%VPY%" -c "import numpy, scipy, librosa, soundfile, sounddevice, PIL, imageio_ffmpeg, deno, qrcode" >nul 2>nul && goto torch
echo  코드 분석 / 재생 프로그램 설치 중... (2~5분)
"%VPY%" %PIP% numpy scipy "librosa>=1.0" soundfile sounddevice pillow imageio-ffmpeg deno qrcode
"%VPY%" -c "import numpy, scipy, librosa, soundfile, sounddevice, PIL, imageio_ffmpeg" >nul 2>nul || goto fail

:torch
rem BTC 코드 인식 모델용 torch (약 200MB). 설치가 안 되는 컴퓨터면 간단 분석으로 동작합니다.
if exist "%HOME_DIR%\torch_tried.txt" goto update
"%VPY%" -c "import torch" >nul 2>nul && goto update
echo  코드 인식 모델(torch) 설치 중... 크기가 커서 3~10분 걸릴 수 있어요.
"%VPY%" %PIP% torch
"%VPY%" -c "import torch" >nul 2>nul || (
    echo  torch 를 설치하지 못했습니다. 간단 분석 방식으로 실행합니다.
    echo  다시 시도하려면 %HOME_DIR%\torch_tried.txt 파일을 지우고 다시 실행하세요.
    echo tried> "%HOME_DIR%\torch_tried.txt"
)

:update
echo  유튜브 받기 기능 최신 버전 확인 중...
"%VPY%" %PIP% -U "yt-dlp[default]"
if errorlevel 1 (
    "%VPY%" -c "import yt_dlp" >nul 2>nul || goto fail
    echo  업데이트는 실패했지만 기존 버전으로 실행합니다.
)
cls
set "PYTHONIOENCODING=utf-8"
"%VPY%" "%~dp0server.py"
echo.
echo  서버가 꺼졌습니다.
pause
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
