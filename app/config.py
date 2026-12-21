from pydantic_settings import BaseSettings
from urllib.parse import quote_plus
from typing import List


class Settings(BaseSettings):
    # 应用
    APP_NAME: str = "EBS 客供料受托加工仓储系统"
    DEBUG: bool = True
    API_PREFIX: str = "/api/v1"

    # 数据库：默认 SQLite（零配置即可运行），生产环境设 USE_SQLITE=false 切 MySQL
    USE_SQLITE: bool = True
    SQLITE_PATH: str = "ebs.db"
    DB_HOST: str = "localhost"
    DB_PORT: int = 3306
    DB_USER: str = "root"
    DB_PASSWORD: str = "123456"
    DB_NAME: str = "ebs"

    # JWT
    SECRET_KEY: str = "ebs-secret-key-change-in-production-2026"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7

    # Redis
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    REDIS_PASSWORD: str = ""

    # RabbitMQ / Celery
    RABBITMQ_URL: str = "amqp://guest:guest@localhost:5672//"

    # MinIO
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET: str = "ebs"
    MINIO_SECURE: bool = False

    @property
    def DATABASE_URL(self) -> str:
        if self.USE_SQLITE:
            import os
            path = self.SQLITE_PATH if os.path.isabs(self.SQLITE_PATH) else os.path.join(os.path.dirname(os.path.dirname(__file__)), self.SQLITE_PATH)
            return f"sqlite:///{path}"
        # 密码含 @ 等特殊字符时必须转义，否则连接串解析失败
        pwd = quote_plus(self.DB_PASSWORD)
        return f"mysql+pymysql://{self.DB_USER}:{pwd}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}?charset=utf8mb4"

    @property
    def REDIS_URL(self) -> str:
        pwd = quote_plus(self.REDIS_PASSWORD) if self.REDIS_PASSWORD else ""
        auth = f":{pwd}@" if pwd else ""
        return f"redis://{auth}{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()
