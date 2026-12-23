from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from sqlalchemy.orm import Session

from ..database import get_db
from ..auth import get_current_user, require_access
from .. import models
from ..utils import to_dict, to_list

# 多维统计/追溯仅管理员可访问
router = APIRouter(
    prefix="/reports", tags=["统计报表"],
    dependencies=[Depends(require_access())],
)

DIM_LABELS = {
    "project": "项目",
    "customer": "甲方",
    "batch": "收货批次",
    "spool": "盘（生产批号）",
    "internal_material": "内部物料",
    "month": "月份",
}
ALLOWED_DIMS = set(DIM_LABELS)


def _parse_dims(dimensions: str):
    return [d.strip() for d in dimensions.split(",") if d.strip()]


def _build_multidim_rows(db: Session, dims: list, start: date = None, end: date = None) -> dict:
    """构建多维统计行。

    数量口径统一为「内部物料单位」：
    - 收货数量 = 批次收货量 × 映射换算系数（与生成库存时的口径一致）
    - 出库数量 = 有效出库明细数量（已撤回、已删除的单据不计入）
    - 损耗数量 = 加工损耗登记量（内部物料单位）
    """
    # 项目/客户/内部物料名称映射
    projects = {p.id: p.name for p in db.query(models.Project).all()}
    customers = {c.id: c.name for c in db.query(models.Customer).all()}
    imats = {i.id: i.name for i in db.query(models.InternalMaterial).all()}

    # 客户物料 -> 换算系数（取首条有效映射，与 resolve_internal_material 一致）
    coeff_map = {}
    for m in db.query(models.MaterialMapping).filter(
        models.MaterialMapping.status == 1, models.MaterialMapping.is_deleted == 0
    ).all():
        if m.customer_material_id not in coeff_map:
            coeff_map[m.customer_material_id] = m.coefficient or Decimal("1")

    # 收货聚合（按批次）
    batch_q = db.query(models.Batch).filter(models.Batch.is_deleted == 0)
    if start:
        batch_q = batch_q.filter(models.Batch.receive_date >= start)
    if end:
        batch_q = batch_q.filter(models.Batch.receive_date <= end)
    batches = batch_q.all()
    batch_ids = {b.id for b in batches}

    # 出库聚合（按明细），排除已撤回/已删除单据，并与收货使用相同的到货日范围
    out_q = db.query(models.OutboundDetail, models.OutboundOrder, models.Batch).join(
        models.OutboundOrder, models.OutboundDetail.outbound_id == models.OutboundOrder.id
    ).join(models.Batch, models.OutboundDetail.batch_id == models.Batch.id).filter(
        models.OutboundDetail.is_deleted == 0,
        models.OutboundOrder.is_deleted == 0,
        models.OutboundOrder.status != "withdrawn",
    )
    if start:
        out_q = out_q.filter(models.Batch.receive_date >= start)
    if end:
        out_q = out_q.filter(models.Batch.receive_date <= end)

    # 损耗聚合（按批次），仅统计本次收货范围内的批次
    loss_by_batch = {}
    for l in db.query(models.LossRecord).filter(models.LossRecord.is_deleted == 0).all():
        if l.batch_id in batch_ids:
            loss_by_batch[l.batch_id] = loss_by_batch.get(l.batch_id, Decimal("0")) + (l.qty or 0)

    def dim_values(batch):
        vals = {}
        for d in dims:
            if d == "project":
                vals["project"] = projects.get(batch.project_id, str(batch.project_id))
            elif d == "customer":
                vals["customer"] = customers.get(batch.customer_id, str(batch.customer_id))
            elif d == "batch":
                vals["batch"] = batch.batch_no
            elif d == "spool":
                vals["spool"] = batch.spool_no or batch.batch_no
            elif d == "internal_material":
                vals["internal_material"] = imats.get(batch.internal_material_id, str(batch.internal_material_id))
            elif d == "month":
                vals["month"] = batch.receive_date.strftime("%Y-%m") if batch.receive_date else "unknown"
        return vals

    def new_row(key):
        return {
            **dict(key),
            "receive_qty": Decimal("0"),
            "outbound_qty": Decimal("0"),
            "loss_qty": Decimal("0"),
            "first_receive_date": None,
            "last_receive_date": None,
        }

    def touch_dates(row, receive_date):
        if not receive_date:
            return
        if row["first_receive_date"] is None or receive_date < row["first_receive_date"]:
            row["first_receive_date"] = receive_date
        if row["last_receive_date"] is None or receive_date > row["last_receive_date"]:
            row["last_receive_date"] = receive_date

    agg = {}
    # 聚合收货（换算为内部物料单位）
    for b in batches:
        key = tuple(sorted(dim_values(b).items()))
        row = agg.setdefault(key, new_row(key))
        row["receive_qty"] += (b.qty or 0) * coeff_map.get(b.customer_material_id, Decimal("1"))
        touch_dates(row, b.receive_date)

    # 聚合出库（按出库来源批次所属维度）
    for detail, order, batch in out_q.all():
        key = tuple(sorted(dim_values(batch).items()))
        row = agg.setdefault(key, new_row(key))
        row["outbound_qty"] += detail.qty or 0

    # 聚合加工损耗
    for b in batches:
        if b.id not in loss_by_batch:
            continue
        key = tuple(sorted(dim_values(b).items()))
        agg.setdefault(key, new_row(key))["loss_qty"] += loss_by_batch[b.id]

    rows = []
    for row in agg.values():
        item = dict(row)
        for field in ("receive_qty", "outbound_qty", "loss_qty"):
            item[field] = float(Decimal(item[field]).quantize(Decimal("0.001")))
        for field in ("first_receive_date", "last_receive_date"):
            item[field] = item[field].isoformat() if item[field] else None
        rows.append(item)

    return {"dimensions": dims, "rows": rows}


def _check_dims(dims):
    for d in dims:
        if d not in ALLOWED_DIMS:
            return f"不支持的维度：{d}"
    return None


@router.get("/multidim", response_model=dict)
def multidim(
    dimensions: str = Query(..., description="逗号分隔：project,customer,batch,internal_material,month"),
    start: date = None, end: date = None,
    db: Session = Depends(get_db), user=Depends(get_current_user),
):
    """多维统计：按维度聚合收货数量、出库数量、损耗数量。"""
    dims = _parse_dims(dimensions)
    err = _check_dims(dims)
    if err:
        return {"code": 1, "message": err, "data": None}
    return {"code": 0, "message": "ok", "data": _build_multidim_rows(db, dims, start, end)}


@router.get("/multidim/export")
def export_multidim(
    dimensions: str = Query(..., description="逗号分隔：project,customer,batch,internal_material,month"),
    start: date = None, end: date = None,
    db: Session = Depends(get_db), user=Depends(get_current_user),
):
    """将当前检索条件下的多维统计数据导出为 Excel。"""
    dims = _parse_dims(dimensions)
    err = _check_dims(dims)
    if err:
        return {"code": 1, "message": err, "data": None}

    result = _build_multidim_rows(db, dims, start, end)
    exported_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    start_text = start.isoformat() if start else "全部"
    end_text = end.isoformat() if end else "全部"

    wb = Workbook()
    ws = wb.active
    ws.title = "多维统计"

    headers = [DIM_LABELS.get(d, d) for d in dims] + [
        "收货数量(内部物料单位)", "出库数量(内部物料单位)", "损耗数量",
        "统计开始时间", "统计结束时间", "导出时间",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row in result["rows"]:
        ws.append(
            [row.get(d, "") for d in dims]
            + [
                row["receive_qty"], row["outbound_qty"], row["loss_qty"],
                start_text, end_text, exported_at,
            ]
        )

    for i, _ in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = 18

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"多维统计_{datetime.now().strftime('%Y%m%d%H%M%S')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=multidim_report.xlsx; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/batch-trace/{batch_id}", response_model=dict)
def batch_trace(batch_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """盘全链路追溯：盘 → 收货 → 质检 → 工单 → 出库。"""
    b = db.query(models.Batch).filter(models.Batch.id == batch_id).first()
    if not b:
        return {"code": 1, "message": "盘不存在", "data": None}
    receipt = db.query(models.GoodsReceipt).filter(models.GoodsReceipt.id == b.receipt_id).first()
    inspections = db.query(models.QualityInspection).filter(models.QualityInspection.receipt_item_id == batch_id).all()
    wo_ids = [
        d.work_order_id for d in db.query(models.WorkOrderSpool).filter(
            models.WorkOrderSpool.batch_id == batch_id, models.WorkOrderSpool.is_deleted == 0
        ).all()
    ]
    work_orders = db.query(models.WorkOrder).filter(models.WorkOrder.id.in_(wo_ids)).all() if wo_ids else []
    wo_spools = db.query(models.WorkOrderSpool).filter(
        models.WorkOrderSpool.batch_id == batch_id, models.WorkOrderSpool.is_deleted == 0
    ).all()
    outbounds = db.query(models.OutboundDetail, models.OutboundOrder).join(
        models.OutboundOrder, models.OutboundDetail.outbound_id == models.OutboundOrder.id
    ).filter(models.OutboundDetail.batch_id == batch_id).all()
    return {"code": 0, "message": "ok", "data": {
        "batch": to_dict(b),
        "receipt": to_dict(receipt),
        "inspections": to_list(inspections),
        "work_orders": to_list(work_orders),
        "work_order_spools": to_list(wo_spools),
        "outbounds": [{"detail": to_dict(d), "order": to_dict(o)} for d, o in outbounds],
    }}
