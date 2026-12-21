import io
from datetime import datetime
from decimal import Decimal
from sqlalchemy.orm import Session
from . import models


def gen_no(db: Session, model, prefix: str, field: str) -> str:
    """生成业务单号，格式：前缀 + YYYYMMDD + 4位序号。"""
    today = datetime.now().strftime("%Y%m%d")
    like = f"{prefix}{today}%"
    count = db.query(model).filter(getattr(model, field).like(like)).count() + 1
    return f"{prefix}{today}{count:04d}"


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
