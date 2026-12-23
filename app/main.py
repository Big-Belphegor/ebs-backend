from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .config import settings
from .auth import hash_password, cleanup_invalid_roles
from .database import SessionLocal, engine
from . import models
from .routers import (
    auth, basic, materials, imports, inbound, inventory,
    processing, outbound, quotations, scan, reports,
)

app = FastAPI(title=settings.APP_NAME, version="1.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ROUTERS = [
    auth.router, basic.router, materials.router, imports.router,
    inbound.router, inventory.router, processing.router, outbound.router,
    quotations.router, scan.router, reports.router,
]
for r in ROUTERS:
    app.include_router(r, prefix=settings.API_PREFIX)


@app.on_event("startup")
def startup():
    """首次启动自动建表并创建默认管理员账号。"""
    models.Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        admin = db.query(models.User).filter(models.User.username == "admin").first()
        if not admin:
            db.add(models.User(
                username="admin",
                password_hash=hash_password("admin123"),
                real_name="系统管理员",
                role="admin",
                project_ids=None,
                status=1,
            ))
            db.commit()
        cleanup_invalid_roles(db)
    finally:
        db.close()


@app.get("/health")
def health():
    return {"status": "ok", "app": settings.APP_NAME}
