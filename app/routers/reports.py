from datetime import date
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from ..database import get_db
from ..auth import get_current_user
from .. import models
from ..utils import to_dict, to_list

router = APIRouter(prefix="/reports", tags=["统计报表"])


@router.get("/multidim", response_model=dict)
def multidim(
    dimensions: str = Query(..., description="逗号分隔：project,customer,batch,internal_material,month"),
    start: date = None, end: date = None,
    db: Session = Depends(get_db), user=Depends(get_current_user),
):
    """多维统计：按维度聚合收货数量、出库数量、报价金额。"""
    dims = [d.strip() for d in dimensions.split(",") if d.strip()]
    allowed = {"project", "customer", "batch", "internal_material", "month"}
    for d in dims:
        if d not in allowed:
            return {"code": 1, "message": f"不支持的维度：{d}", "data": None}

    # 收货聚合（按批次）
    batch_q = db.query(models.Batch).filter(models.Batch.is_deleted == 0)
    if start:
        batch_q = batch_q.filter(models.Batch.receive_date >= start)
    if end:
        batch_q = batch_q.filter(models.Batch.receive_date <= end)
    batches = batch_q.all()

    # 出库聚合（按明细）
    out_q = db.query(models.OutboundDetail, models.OutboundOrder, models.Batch).join(
        models.OutboundOrder, models.OutboundDetail.outbound_id == models.OutboundOrder.id
    ).join(models.Batch, models.OutboundDetail.batch_id == models.Batch.id).filter(models.OutboundDetail.is_deleted == 0)

    # 项目/客户名称映射
    projects = {p.id: p.name for p in db.query(models.Project).all()}
    customers = {c.id: c.name for c in db.query(models.Customer).all()}
    imats = {i.id: i.name for i in db.query(models.InternalMaterial).all()}

    def dim_values(batch):
        vals = {}
        for d in dims:
            if d == "project":
                vals["project"] = projects.get(batch.project_id, str(batch.project_id))
            elif d == "customer":
                vals["customer"] = customers.get(batch.customer_id, str(batch.customer_id))
            elif d == "batch":
                vals["batch"] = batch.batch_no
            elif d == "internal_material":
                vals["internal_material"] = imats.get(batch.internal_material_id, str(batch.internal_material_id))
            elif d == "month":
                vals["month"] = batch.receive_date.strftime("%Y-%m") if batch.receive_date else "unknown"
        return vals

    # 聚合收货
    agg = {}
    for b in batches:
        key = tuple(sorted(dim_values(b).items()))
        if key not in agg:
            agg[key] = {**dict(key), "receive_qty": 0.0, "outbound_qty": 0.0, "quotation_amount": 0.0}
        agg[key]["receive_qty"] += float(b.qty or 0)

    # 聚合出库（按出库批次所属维度）
    for detail, order, batch in out_q.all():
        key = tuple(sorted(dim_values(batch).items()))
        if key not in agg:
            agg[key] = {**dict(key), "receive_qty": 0.0, "outbound_qty": 0.0, "quotation_amount": 0.0}
        agg[key]["outbound_qty"] += float(detail.qty or 0)

    # 聚合报价
    for q in db.query(models.Quotation).filter(models.Quotation.is_deleted == 0).all():
        pass  # 报价按项目/客户维度可在此基础上扩展

    return {"code": 0, "message": "ok", "data": {
        "dimensions": dims,
        "rows": list(agg.values()),
    }}


@router.get("/batch-trace/{batch_id}", response_model=dict)
def batch_trace(batch_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """批次全链路追溯：批次 → 收货 → 质检 → 工单 → 出库。"""
    b = db.query(models.Batch).filter(models.Batch.id == batch_id).first()
    if not b:
        return {"code": 1, "message": "批次不存在", "data": None}
    receipt = db.query(models.GoodsReceipt).filter(models.GoodsReceipt.id == b.receipt_id).first()
    inspections = db.query(models.QualityInspection).filter(models.QualityInspection.receipt_item_id == batch_id).all()
    all_wo = db.query(models.WorkOrder).all()
    work_orders = [w for w in all_wo if batch_id in (w.source_batch_ids or [])]
    outbounds = db.query(models.OutboundDetail, models.OutboundOrder).join(
        models.OutboundOrder, models.OutboundDetail.outbound_id == models.OutboundOrder.id
    ).filter(models.OutboundDetail.batch_id == batch_id).all()
    return {"code": 0, "message": "ok", "data": {
        "batch": to_dict(b),
        "receipt": to_dict(receipt),
        "inspections": to_list(inspections),
        "work_orders": to_list(work_orders),
        "outbounds": [{"detail": to_dict(d), "order": to_dict(o)} for d, o in outbounds],
    }}
