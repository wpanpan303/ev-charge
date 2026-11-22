@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 "scripts\setup_project.py" %*
) else (
    python -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 else 1)" >nul 2>nul
    if not errorlevel 1 (
        python -X utf8 "scripts\setup_project.py" %*
    ) else (
        py -3.13 -X utf8 "scripts\setup_project.py" %*
    )
)
set "SETUP_EXIT=%ERRORLEVEL%"
if not "%SETUP_EXIT%"=="0" echo 请从已配置好的Python 3.13环境运行脚本，程序不会自动安装软件。
pause
popd
exit /b %SETUP_EXIT%
