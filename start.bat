@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  EBS 后端服务启动
echo ============================================
if not exist ".venv" (
    echo 首次运行：创建虚拟环境并安装依赖...
    python -m venv .venv
    call .venv\Scripts\activate
    pip install -r requirements.txt
) else (
    call .venv\Scripts\activate
)
echo 启动服务 http://127.0.0.1:8000
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
pause
