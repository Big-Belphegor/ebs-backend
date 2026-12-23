"""数据库初始化脚本（幂等，可重复运行）。

步骤：
1. 连接 MySQL 服务器，创建 ebs 数据库（若不存在）
2. 创建全部业务表
3. 创建默认管理员 admin/admin123（若不存在）
4. 验证表数量与管理员账号
"""
import sys
import os
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymysql
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError as SAOperationalError
from app.config import settings
from app.database import SessionLocal
from app.models import Base, User
from app.auth import hash_password, cleanup_invalid_roles


def create_database():
    if settings.USE_SQLITE:
        print("[1/4] 使用 SQLite，跳过建库步骤")
        return
    print(f"[1/4] 连接 MySQL {settings.DB_HOST}:{settings.DB_PORT} 并检查数据库 {settings.DB_NAME} ...")
    conn = pymysql.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{settings.DB_NAME}` "
                "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
        print(f"      数据库 {settings.DB_NAME} 就绪")
    finally:
        conn.close()


def create_tables():
    print("[2/4] 创建全部业务表 ...")
    engine = create_engine(settings.DATABASE_URL)
    Base.metadata.create_all(bind=engine)
    insp = inspect(engine)
    tables = insp.get_table_names()
    print(f"      完成，共 {len(tables)} 张表")
    return tables


def migrate_columns():
    """为已存在的表幂等补充新增列（create_all 不会修改已有表结构）。"""
    print("[2.5/4] 检查并补充新增列 ...")
    engine = create_engine(settings.DATABASE_URL)
    insp = inspect(engine)
    existing = {t: {c["name"] for c in insp.get_columns(t)} for t in insp.get_table_names()}
    wanted = {
        "project": {"customer_id": "BIGINT"},
        "customer": {"project_ids": "JSON"},
        "inbound_notice_item": {
            "item_no": "VARCHAR(50)",
            "expected_date": "DATETIME",
            "spool_no": "VARCHAR(100)",
            "material_desc": "VARCHAR(200)",
        },
        "batch": {
            "spool_no": "VARCHAR(100)",
            "notice_item_id": "BIGINT",
            "current_length": "DECIMAL(12,3)",
            "unit": "VARCHAR(20)",
        },
        "work_order": {"loss_qty": "DECIMAL(12,3)"},
        "work_order_step": {"batch_id": "BIGINT"},
        "outbound_detail": {"spool_no": "VARCHAR(100)"},
        "import_record": {"file_name": "VARCHAR(255)"},
    }
    with engine.begin() as conn:
        for table, cols in wanted.items():
            for col, coltype in cols.items():
                if table in existing and col not in existing[table]:
                    conn.execute(text(f"ALTER TABLE `{table}` ADD COLUMN `{col}` {coltype} NULL"))
                    print(f"      已补充 {table}.{col}")


def create_admin():
    print("[3/4] 初始化管理员账号 ...")
    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        if admin:
            print("      管理员 admin 已存在，跳过")
        else:
            db.add(User(
                username="admin",
                password_hash=hash_password("admin123"),
                real_name="系统管理员",
                role="admin",
                project_ids=None,
                status=1,
            ))
            db.commit()
            print("      管理员 admin 创建成功（初始密码 admin123）")
        removed = cleanup_invalid_roles(db)
        if removed:
            print(f"      已清理 {removed} 个废弃角色用户")
    finally:
        db.close()


def verify(tables):
    print("[4/4] 验证初始化结果 ...")
    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        assert admin is not None, "管理员账号不存在"
        assert len(tables) >= 20, f"表数量异常：{len(tables)}"
        print(f"      表数量：{len(tables)}（正常）")
        print(f"      管理员：{admin.username} / role={admin.role}（正常）")
    finally:
        db.close()


def is_transient_conn_error(exc):
    """网络闪断类错误（连接超时/连接被重置）才重试，业务错误直接抛出。"""
    orig = exc.orig if isinstance(exc, SAOperationalError) else exc
    return (
        isinstance(orig, pymysql.err.OperationalError)
        and orig.args
        and orig.args[0] in (2003, 2006, 2013)
    )


def run():
    print("=" * 50)
    print("EBS 数据库初始化")
    print("=" * 50)
    create_database()
    tables = create_tables()
    migrate_columns()
    create_admin()
    verify(tables)
    print("=" * 50)
    print("初始化完成，全部检查通过")
    print("=" * 50)


if __name__ == "__main__":
    # 各步骤幂等，网络闪断导致连接超时时重跑整个流程是安全的
    for attempt in range(1, 6):
        try:
            run()
            break
        except (pymysql.err.OperationalError, SAOperationalError) as exc:
            if not is_transient_conn_error(exc) or attempt == 5:
                raise
            print(f"[警告] 第 {attempt}/5 次尝试遇到数据库连接闪断，2 秒后重试：{exc}")
            time.sleep(2)
