@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Project Python is missing: .venv\Scripts\python.exe
    echo See README.md for environment setup.
    pause
    popd
    exit /b 1
)
".venv\Scripts\python.exe" "start_demo.py"
set "DEMO_EXIT=%ERRORLEVEL%"
if not "%DEMO_EXIT%"=="0" pause
popd
exit /b %DEMO_EXIT%
