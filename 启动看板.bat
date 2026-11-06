@echo off
chcp 65001 >nul
REM 双击启动拉美趋势选品助手看板；优先使用 latam-trend conda 环境的 Python，找不到则回退到系统 python。
cd /d "%~dp0"

set "PY=C:\Users\Administrator\miniconda3\envs\latam-trend\python.exe"
if not exist "%PY%" set "PY=python"

echo 正在启动看板，启动后会自动打开浏览器（关闭本窗口即停止服务）...
"%PY%" run.py %*

echo.
echo 服务已退出。若上方提示缺少依赖，请执行：pip install -r requirements.txt
pause
