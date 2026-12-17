@echo off
chcp 65001 >nul
cd /d "%~dp0"
if "%SSHX_HTTP_TOKEN%"=="" (
  echo 未设置 SSHX_HTTP_TOKEN，请先设置环境变量或用命令行启动。
  echo 示例：set SSHX_HTTP_TOKEN=your_token ^&^& python sshx_http.py
  echo.
  pause
  exit /b 1
)
python sshx_http.py --port 8765
pause
