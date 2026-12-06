@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0web"

where node >nul 2>nul
if errorlevel 1 (
  echo [错误] 没找到 Node.js。Vue 正式版界面需要 Node 18 以上：https://nodejs.org/
  pause
  exit /b 1
)

echo [1/3] 检查后端是否在 127.0.0.1:8000 ...
powershell -NoProfile -Command "try { (Invoke-WebRequest -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 3 -UseBasicParsing).StatusCode | Out-Null; exit 0 } catch { exit 1 }"
if errorlevel 1 (
  echo [提示] 后端没起来。请先在另一个终端运行 start_demo.cmd（它会启动 API 8501 看板与 MQTT），
  echo        本脚本只负责启动 Vue 界面；后端未就绪时页面会显示"快照（非实时）"。
  echo.
)

if not exist node_modules (
  echo [2/3] 首次运行，正在安装前端依赖（约 1-2 分钟）...
  call npm install
  if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络或 Node 版本。
    pause
    exit /b 1
  )
) else (
  echo [2/3] 依赖已存在，跳过安装。
)

echo [3/3] 启动 Vue 正式版界面：http://localhost:5173
echo        （如果 5173 被占用，可改用：npm run dev -- --port 5180）
echo        关闭本窗口即停止前端；不影响后端。
echo.
call npm run dev

endlocal
