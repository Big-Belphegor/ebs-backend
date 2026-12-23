import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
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


def parse_decimal(value):
    """将 Excel 单元格值解析为 Decimal，失败返回 None。

    长度统一用 Decimal，避免 float 带来的精度误差。
    """
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def parse_datetime(value):
    """将 Excel 单元格值解析为 datetime，失败返回 None。

    兼容 datetime/date 对象与常见字符串格式。
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("/", "-").replace(".", "-")
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y-%m-%dT%H:%M:%S",
        "%Y%m%d%H%M%S",
        "%Y%m%d",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def batch_process_progress_map(db: Session, batch_ids):
    """按盘推导加工进度：unprocessed 未加工 / processing 加工中 / done 完成加工。

    依据工单投料明细及工单状态推导（无需额外存储字段）：
    - 存在未完工工单（created/processing）的投料盘 -> 加工中（优先）
    - 否则存在已完工工单（done）的投料盘 -> 完成加工
    - 其他 -> 未加工
    """
    if not batch_ids:
        return {}
    rows = (
        db.query(models.WorkOrderSpool.batch_id, models.WorkOrder.status)
        .join(models.WorkOrder, models.WorkOrderSpool.work_order_id == models.WorkOrder.id)
        .filter(
            models.WorkOrderSpool.batch_id.in_(batch_ids),
            models.WorkOrderSpool.is_deleted == 0,
            models.WorkOrder.is_deleted == 0,
        )
        .all()
    )
    progress = {}
    for batch_id, wo_status in rows:
        if wo_status == "done":
            if progress.get(batch_id) != "processing":
                progress[batch_id] = "done"
        else:
            progress[batch_id] = "processing"
    return progress


def spool_exists(db: Session, customer_id: int, spool_no: str) -> bool:
    """判断该甲方下生产批号是否已被占用（清单明细或已收货的盘）。

    生产批号是盘的业务唯一标识，用于拦截重复导入，避免同一盘被重复建档。
    """
    if not spool_no:
        return False
    item = (
        db.query(models.InboundNoticeItem)
        .join(models.InboundNotice, models.InboundNoticeItem.notice_id == models.InboundNotice.id)
        .filter(
            models.InboundNotice.customer_id == customer_id,
            models.InboundNotice.is_deleted == 0,
            models.InboundNoticeItem.spool_no == spool_no,
            models.InboundNoticeItem.is_deleted == 0,
        )
        .first()
    )
    if item:
        return True
    batch = (
        db.query(models.Batch)
        .filter(
            models.Batch.customer_id == customer_id,
            models.Batch.spool_no == spool_no,
            models.Batch.is_deleted == 0,
        )
        .first()
    )
    return batch is not None
