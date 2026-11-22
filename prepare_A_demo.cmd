@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Missing .venv. Follow README to install the project environment.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 scripts\prepare_A_demo.py
if errorlevel 1 (
    echo A checks failed. See the error above. The previous success page is invalidated.
    pause
    exit /b 1
)
start "" "%~dp0runs\A_report\A_progress.html"
echo A report is ready. MQTT check is only A-to-broker-to-subscriber.
pause
