# 后端镜像：FastAPI + uvicorn
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 先装依赖，利用 Docker 层缓存； cryptographic / bcrypt 等均有 manylinux wheel
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/

# 应用代码（.env 由 compose 的 env_file 注入，不进镜像）
COPY app/ ./app/
COPY scripts/ ./scripts/

# pydantic-settings 需要一个可解析的 env_file；真实值由环境变量覆盖
RUN touch .env

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
