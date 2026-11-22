@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo 未找到项目Python：.venv\Scripts\python.exe
    echo 请按README建立Python 3.13环境并安装requirements-lock.txt。
    pause
    popd
    exit /b 1
)
if "%~1"=="" (
    ".venv\Scripts\python.exe" "start_demo.py" --choose-mode --open-browser
) else (
    ".venv\Scripts\python.exe" "start_demo.py" %*
)
set "DEMO_EXIT=%ERRORLEVEL%"
if not "%DEMO_EXIT%"=="0" pause
popd
exit /b %DEMO_EXIT%
