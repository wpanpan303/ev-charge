@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "DEMO_ARGS=%*"
if "%~1"=="" set "DEMO_ARGS=--choose-mode --open-browser"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" "start_demo.py" %DEMO_ARGS%
) else (
    python -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 else 1)" >nul 2>nul
    if not errorlevel 1 (
        python "start_demo.py" %DEMO_ARGS%
    ) else (
        py -3.13 "start_demo.py" %DEMO_ARGS%
    )
)
set "DEMO_EXIT=%ERRORLEVEL%"
if not "%DEMO_EXIT%"=="0" pause
popd
exit /b %DEMO_EXIT%
