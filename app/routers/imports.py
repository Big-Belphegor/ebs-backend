"""待接收清单导入（固定字段）。

导入字段固定为：物料编码、物料描述、生产批号、数量（米）、预计到货时间。
- 物料编码：按当前逻辑精确匹配客户物料
- 物料描述：原样保留，不参与匹配
- 生产批号：作为该行物料（盘）的唯一标识，用于拦截重复导入
- 数量（米）：该盘的长度
- 预计到货时间：解析为明细级到货时间，并回填清单主表

模板配置功能已移除，不再支持自定义字段。
"""
import os
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy.orm import Session

from ..database import get_db
from ..schemas import Resp
from ..auth import get_current_user, require_access, ROLE_WAREHOUSE, ROLE_VIEWER
from .. import models
from ..utils import (
    to_dict, to_list, gen_no, gen_item_no,
    parse_decimal, parse_datetime, spool_exists, ensure_project_active,
)

# 仓储作业：仓储可读写，查看仅可读，管理员全部权限
router = APIRouter(
    prefix="/imports", tags=["清单导入"],
    dependencies=[Depends(require_access(
        read_roles={ROLE_WAREHOUSE, ROLE_VIEWER}, write_roles={ROLE_WAREHOUSE},
    ))],
)

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

# 固定字段的表头别名：按表头名定位列，兼容甲方 Excel 的列顺序差异
HEADER_ALIASES = {
    "material_code": ["物料编码", "客户物料编码", "物料代码", "物料号", "material_code", "code"],
    "material_desc": ["物料描述", "物料名称", "描述", "名称", "material_desc", "description", "name"],
    "spool_no": ["生产批号", "批号", "盘号", "spool_no", "batch_no", "lot_no"],
    "qty": ["数量（米）", "数量(米)", "数量", "长度（米）", "长度(米)", "长度", "qty", "quantity", "length"],
    "expected_date": ["预计到货时间", "预计到货", "预计到货日期", "expected_date", "arrival_date"],
}
REQUIRED_FIELDS = ["material_code", "spool_no", "qty", "expected_date"]
FIELD_LABELS = {
    "material_code": "物料编码",
    "material_desc": "物料描述",
    "spool_no": "生产批号",
    "qty": "数量（米）",
    "expected_date": "预计到货时间",
}
UNIT = "m"


def _norm(text) -> str:
    """归一化表头：去空白（含全角空格）并转小写，便于匹配别名。"""
    return str(text).strip().replace(" ", "").replace("　", "").lower()


def _locate_columns(header_row) -> dict:
    """按表头别名定位各固定字段所在列，返回 {字段: 列索引}。"""
    normalized = {}
    for idx, cell in enumerate(header_row):
        if cell is None:
            continue
        key = _norm(cell)
        if key and key not in normalized:
            normalized[key] = idx

    columns = {}
    for field, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            idx = normalized.get(_norm(alias))
            if idx is not None:
                columns[field] = idx
                break
    return columns


@router.get("/records", response_model=Resp)
def list_records(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return Resp(data=to_list(db.query(models.ImportRecord).order_by(models.ImportRecord.id.desc()).all()))


@router.get("/records/{rid}", response_model=Resp)
def get_record(rid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    r = db.query(models.ImportRecord).filter(models.ImportRecord.id == rid).first()
    if not r:
        raise HTTPException(status_code=404, detail="导入记录不存在")
    return Resp(data=to_dict(r))


@router.post("/excel", response_model=Resp)
def import_excel(
    project_id: int = Form(...),
    customer_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """按固定字段解析 Excel，生成待接收清单。每行数据代表一盘物料。"""
    import openpyxl

    ensure_project_active(db, project_id)

    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    filename = f"import_{ts}_{file.filename}"
    filepath = os.path.join(UPLOAD_DIR, filename)
    with open(filepath, "wb") as f:
        f.write(file.file.read())

    record = models.ImportRecord(
        file_url=filepath, file_name=file.filename, status="processing",
    )
    db.add(record)
    db.commit()
    db.refresh(record)

    errors = []
    success = 0
    items = []
    item_dates = []
    total_rows = 0
    try:
        wb = openpyxl.load_workbook(filepath, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            raise ValueError("Excel 为空，缺少表头行")

        columns = _locate_columns(rows[0])
        missing = [FIELD_LABELS[f] for f in REQUIRED_FIELDS if f not in columns]
        if missing:
            expected = "、".join(FIELD_LABELS[f] for f in REQUIRED_FIELDS)
            raise ValueError(f"表头缺少必需列：{'、'.join(missing)}。要求的表头为：{expected}")

        data_rows = rows[1:]
        total_rows = len(data_rows)
        record.total_rows = total_rows

        seen_spool_nos = set()
        for offset, row in enumerate(data_rows, start=2):
            if all(cell is None or str(cell).strip() == "" for cell in row):
                continue

            def cell(field):
                idx = columns.get(field)
                if idx is None or idx >= len(row):
                    return None
                return row[idx]

            raw_code = str(cell("material_code") or "").strip()
            spool_no = str(cell("spool_no") or "").strip()
            desc = cell("material_desc")
            qty = parse_decimal(cell("qty"))
            expected_date = parse_datetime(cell("expected_date"))

            if not raw_code:
                errors.append(f"第{offset}行缺少物料编码")
                continue
            if not spool_no:
                errors.append(f"第{offset}行缺少生产批号")
                continue
            if qty is None:
                errors.append(f"第{offset}行数量格式错误：{cell('qty')}")
                continue
            if qty <= 0:
                errors.append(f"第{offset}行数量必须大于 0：{qty}")
                continue
            if expected_date is None:
                errors.append(f"第{offset}行预计到货时间格式错误：{cell('expected_date')}")
                continue

            # 生产批号是盘的唯一标识：文件内重复、甲方下已存在都视为重复
            if spool_no in seen_spool_nos:
                errors.append(f"第{offset}行生产批号[{spool_no}]在本文件内重复")
                continue
            if spool_exists(db, customer_id, spool_no):
                errors.append(f"第{offset}行生产批号[{spool_no}]已存在，不可重复导入")
                continue

            cm = db.query(models.CustomerMaterial).filter(
                models.CustomerMaterial.customer_id == customer_id,
                models.CustomerMaterial.code == raw_code,
                models.CustomerMaterial.is_deleted == 0,
            ).first()
            if not cm:
                errors.append(f"第{offset}行物料编码[{raw_code}]未匹配到客户物料主数据")
                continue

            seen_spool_nos.add(spool_no)
            items.append({
                "raw_code": raw_code,
                "spool_no": spool_no,
                "material_desc": str(desc).strip() if desc is not None else None,
                "customer_material_id": cm.id,
                "qty": qty,
                "expected_date": expected_date,
            })
            item_dates.append(expected_date)
            success += 1

        record.success_rows = success
        record.error_log = "\n".join(errors) if errors else None
        notice_id = None
        if success > 0:
            notice = models.InboundNotice(
                notice_no=gen_no(db, models.InboundNotice, "IN", "notice_no"),
                project_id=project_id, customer_id=customer_id, source="import",
                import_record_id=record.id, status="pending",
                expected_date=min(item_dates).date() if item_dates else None,
            )
            db.add(notice)
            db.flush()
            for seq, it in enumerate(items, start=1):
                db.add(models.InboundNoticeItem(
                    notice_id=notice.id,
                    item_no=gen_item_no(seq),
                    spool_no=it["spool_no"],
                    raw_code=it["raw_code"],
                    material_desc=it["material_desc"],
                    customer_material_id=it["customer_material_id"],
                    qty=it["qty"],
                    unit=UNIT,
                    expected_date=it["expected_date"],
                    status="matched",
                ))
            notice_id = notice.id

        record.status = "success" if success > 0 else "failed"
        db.commit()
        return Resp(data={
            "record_id": record.id, "notice_id": notice_id,
            "success": success, "errors": errors,
        })
    except Exception as e:
        # 生成失败时回滚，避免残留的清单/明细被一并提交；仅保留导入日志
        db.rollback()
        record.total_rows = total_rows
        record.success_rows = success
        record.status = "failed"
        row_errors = "\n".join(errors)
        detail = f"导入失败：{e}"
        record.error_log = (row_errors + "\n" + detail) if row_errors else detail
        db.commit()
        return Resp(code=1, message=f"解析失败：{e}", data={"record_id": record.id, "notice_id": None})
