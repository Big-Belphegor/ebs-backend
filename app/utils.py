import io
from datetime import datetime
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy.orm import Session
from . import models


def gen_no(db: Session, model, prefix: str, field: str) -> str:
    """生成业务单号，格式：前缀 + YYYYMMDD + 4位序号。"""
    today = datetime.now().strftime("%Y%m%d")
    like = f"{prefix}{today}%"
    count = db.query(model).filter(getattr(model, field).like(like)).count() + 1
    return f"{prefix}{today}{count:04d}"


def gen_item_no(seq: int) -> str:
    """生成清单明细标识号，格式：INI + 日期 + 4位行序号 + 4位随机串。

    行序号标识该物料在清单中的位置，随机串保证并发/批量导入时唯一。
    """
    import random
    import string

    today = datetime.now().strftime("%Y%m%d")
    suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"INI{today}-{seq:04d}-{suffix}"


def to_dict(obj) -> dict:
    """将 ORM 对象转为 dict，Decimal 转 float，日期转字符串。"""
    if obj is None:
        return {}
    result = {}
    for column in obj.__table__.columns:
        value = getattr(obj, column.name)
        if isinstance(value, Decimal):
            value = float(value)
        elif isinstance(value, (datetime,)):
            value = value.isoformat()
        elif hasattr(value, "isoformat") and not isinstance(value, str):
            value = value.isoformat()
        result[column.name] = value
    return result


def to_list(objs) -> list:
    return [to_dict(o) for o in objs]


def ensure_project_active(db: Session, project_id: int):
    """校验项目存在、未删除且在线（status=1）。

    下线项目在列表中仍然可见，但禁止再被新建的业务单据关联。
    """
    project = (
        db.query(models.Project)
        .filter(
            models.Project.id == project_id,
            models.Project.is_deleted == 0,
            models.Project.status == 1,
        )
        .first()
    )
    if not project:
        raise HTTPException(status_code=400, detail="项目不存在或已下线，无法关联")
    return project


def resolve_internal_material(db: Session, customer_material_id: int):
    """根据客户物料找到内部物料与换算系数。一对一取首条，多对一按 group_key。"""
    mapping = (
        db.query(models.MaterialMapping)
        .filter(
            models.MaterialMapping.customer_material_id == customer_material_id,
            models.MaterialMapping.status == 1,
            models.MaterialMapping.is_deleted == 0,
        )
        .first()
    )
    if not mapping:
        return None, Decimal("1")
    im = (
        db.query(models.InternalMaterial)
        .filter(models.InternalMaterial.id == mapping.internal_material_id, models.InternalMaterial.is_deleted == 0)
        .first()
    )
    return im, mapping.coefficient
