from datetime import datetime
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import NoticeIn, ReceiveIn, InspectionIn, Resp
from ..auth import get_current_user, require_access, ROLE_WAREHOUSE, ROLE_VIEWER
from .. import models
from ..utils import (
    to_dict, to_list, gen_no, gen_item_no,
    resolve_internal_material, ensure_project_active, spool_exists,
)

# 仓储作业：仓储可读写，查看仅可读，管理员全部权限
router = APIRouter(
    prefix="/inbound", tags=["收货与质检"],
    dependencies=[Depends(require_access(
        read_roles={ROLE_WAREHOUSE, ROLE_VIEWER}, write_roles={ROLE_WAREHOUSE},
    ))],
)


# ---------- 待接收清单 ----------
@router.get("/notices", response_model=Resp)
def list_notices(project_id: int = None, customer_id: int = None, status: str = None,
                 db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.InboundNotice).filter(models.InboundNotice.is_deleted == 0)
    if project_id:
        q = q.filter(models.InboundNotice.project_id == project_id)
    if customer_id:
        q = q.filter(models.InboundNotice.customer_id == customer_id)
    if status:
        q = q.filter(models.InboundNotice.status == status)
    notices = q.order_by(models.InboundNotice.id.desc()).all()
    data = to_list(notices)
    # 批量补齐到货时间（执行收货动作的时间），避免逐条查询
    notice_ids = [x.id for x in notices]
    receipt_dates = {}
    if notice_ids:
        for r in db.query(models.GoodsReceipt).filter(
            models.GoodsReceipt.notice_id.in_(notice_ids), models.GoodsReceipt.is_deleted == 0
        ).all():
            receipt_dates[r.notice_id] = r.receive_date
    for d in data:
        rd = receipt_dates.get(d["id"])
        d["receive_date"] = rd.isoformat() if rd else None
    return Resp(data=data)


@router.get("/notices/{nid}", response_model=Resp)
def get_notice(nid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    n = db.query(models.InboundNotice).filter(models.InboundNotice.id == nid, models.InboundNotice.is_deleted == 0).first()
    if not n:
        raise HTTPException(status_code=404, detail="待接收清单不存在")
    data = to_dict(n)
    data["items"] = to_list(db.query(models.InboundNoticeItem).filter(models.InboundNoticeItem.notice_id == nid).all())
    return Resp(data=data)


@router.post("/notices", response_model=Resp)
def create_notice(payload: NoticeIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    ensure_project_active(db, payload.project_id)
    notice = models.InboundNotice(
        notice_no=gen_no(db, models.InboundNotice, "IN", "notice_no"),
        project_id=payload.project_id, customer_id=payload.customer_id,
        source="manual", expected_date=payload.expected_date, status="pending", remark=payload.remark,
    )
    db.add(notice); db.flush()
    item_dates = []
    seen_spool_nos = set()
    for seq, item in enumerate(payload.items, start=1):
        if item.customer_material_id is None:
            raise HTTPException(status_code=400, detail="手工创建清单时每项必须指定 customer_material_id")
        spool_no = (item.spool_no or "").strip()
        if not spool_no:
            raise HTTPException(status_code=400, detail="手工创建清单时每项必须指定生产批号（盘的唯一标识）")
        if spool_no in seen_spool_nos:
            raise HTTPException(status_code=400, detail=f"生产批号[{spool_no}]在本清单内重复")
        if spool_exists(db, payload.customer_id, spool_no):
            raise HTTPException(status_code=400, detail=f"生产批号[{spool_no}]已存在，不可重复建档")
        seen_spool_nos.add(spool_no)

        db.add(models.InboundNoticeItem(
            notice_id=notice.id, item_no=gen_item_no(seq), spool_no=spool_no, raw_code=item.raw_code,
            material_desc=item.material_desc,
            customer_material_id=item.customer_material_id,
            qty=item.qty, unit=item.unit or "m", attrs=item.attrs, status="matched",
            expected_date=item.expected_date,
        ))
        if item.expected_date:
            item_dates.append(item.expected_date)
    # 主表预计到货取明细中最早时间，便于列表页统一展示
    if item_dates:
        notice.expected_date = min(item_dates).date()
    db.commit(); db.refresh(notice)
    return Resp(data={"id": notice.id, "notice_no": notice.notice_no})


# ---------- 收货 ----------
@router.post("/notices/{nid}/receive", response_model=Resp)
def receive(nid: int, payload: ReceiveIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """按清单明细收货：每条明细生成一盘（batch），打上内部物料标并生成库存。"""
    notice = db.query(models.InboundNotice).filter(models.InboundNotice.id == nid, models.InboundNotice.is_deleted == 0).first()
    if not notice:
        raise HTTPException(status_code=404, detail="待接收清单不存在")

    # 一个清单只允许生成一张收货单，避免重复收货产生重复盘与库存
    existing_receipt = db.query(models.GoodsReceipt).filter(
        models.GoodsReceipt.notice_id == nid, models.GoodsReceipt.is_deleted == 0
    ).first()
    if existing_receipt:
        raise HTTPException(
            status_code=400,
            detail=f"该清单已生成收货单 {existing_receipt.receipt_no}，不可重复收货",
        )

    receipt = models.GoodsReceipt(
        receipt_no=gen_no(db, models.GoodsReceipt, "GR", "receipt_no"),
        notice_id=notice.id, project_id=notice.project_id, customer_id=notice.customer_id,
        receive_date=payload.receive_date or datetime.now(), handler=payload.handler, status="created",
    )
    db.add(receipt); db.flush()

    # 临时库位 TEMP（上架时再整盘转移）
    temp_loc = db.query(models.Location).filter(models.Location.code == "TEMP").first()
    if not temp_loc:
        temp_loc = models.Location(code="TEMP", zone="临时区", rack="TEMP", level="0", position="0", status=1)
        db.add(temp_loc); db.flush()

    batch_nos = []
    total_qty = Decimal("0")
    for ri in payload.items:
        item = db.query(models.InboundNoticeItem).filter(
            models.InboundNoticeItem.id == ri.notice_item_id, models.InboundNoticeItem.notice_id == nid
        ).first()
        if not item:
            raise HTTPException(status_code=400, detail=f"清单明细 {ri.notice_item_id} 不存在")
        if item.customer_material_id is None:
            raise HTTPException(status_code=400, detail=f"清单明细 {item.id} 未匹配客户物料，无法收货")

        internal, coeff = resolve_internal_material(db, item.customer_material_id)
        if internal is None:
            raise HTTPException(status_code=400, detail=f"客户物料 {item.customer_material_id} 未配置内部物料映射，无法打标")

        if item.spool_no:
            dup = db.query(models.Batch).filter(
                models.Batch.customer_id == notice.customer_id,
                models.Batch.spool_no == item.spool_no,
                models.Batch.is_deleted == 0,
            ).first()
            if dup:
                raise HTTPException(status_code=400, detail=f"生产批号[{item.spool_no}]已存在盘记录 {dup.batch_no}，不可重复收货")

        batch = models.Batch(
            batch_no=gen_no(db, models.Batch, "B", "batch_no"),
            spool_no=item.spool_no,
            notice_item_id=item.id,
            receipt_id=receipt.id, customer_id=notice.customer_id, project_id=notice.project_id,
            customer_material_id=item.customer_material_id, internal_material_id=internal.id,
            receive_date=receipt.receive_date.date(), qty=ri.qty,
            current_length=(ri.qty * coeff).quantize(Decimal("0.001")),
            unit="m", status="stored",
        )
        db.add(batch); db.flush()

        internal_qty = (ri.qty * coeff).quantize(Decimal("0.001"))
        db.add(models.Inventory(
            batch_id=batch.id, internal_material_id=internal.id, customer_id=notice.customer_id,
            project_id=notice.project_id, location_id=temp_loc.id,
            qty=internal_qty, available_qty=internal_qty, locked_qty=0,
        ))
        item.status = "matched"
        batch_nos.append(batch.batch_no)
        total_qty += ri.qty

    receipt.total_qty = total_qty
    notice.status = "received"
    db.commit()
    return Resp(data={"receipt_id": receipt.id, "receipt_no": receipt.receipt_no, "batch_nos": batch_nos})


@router.get("/receipts", response_model=Resp)
def list_receipts(project_id: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.GoodsReceipt).filter(models.GoodsReceipt.is_deleted == 0)
    if project_id:
        q = q.filter(models.GoodsReceipt.project_id == project_id)
    return Resp(data=to_list(q.order_by(models.GoodsReceipt.id.desc()).all()))


# ---------- 质检 ----------
@router.post("/inspection", response_model=Resp)
def inspect(payload: InspectionIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if payload.result not in ("pass", "reject", "concession"):
        raise HTTPException(status_code=400, detail="质检结果必须为 pass/reject/concession")
    # 找到收货明细对应的批次（receipt_item_id 这里按 batch_id 使用）
    batch = db.query(models.Batch).filter(models.Batch.id == payload.receipt_item_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="对应批次不存在")
    ins = models.QualityInspection(
        receipt_id=batch.receipt_id, receipt_item_id=payload.receipt_item_id,
        result=payload.result, checked_qty=payload.checked_qty,
        inspector=payload.inspector, note=payload.note,
    )
    db.add(ins)
    if payload.result == "reject":
        # 不合格：锁定该批次库存，禁止混拣出库
        invs = db.query(models.Inventory).filter(models.Inventory.batch_id == batch.id).all()
        for inv in invs:
            lock_qty = inv.available_qty
            inv.available_qty = Decimal("0")
            inv.locked_qty = (inv.locked_qty or 0) + lock_qty
        receipt = db.query(models.GoodsReceipt).filter(models.GoodsReceipt.id == batch.receipt_id).first()
        if receipt:
            receipt.status = "inspected"
    db.commit(); db.refresh(ins)
    return Resp(data=to_dict(ins))


@router.get("/inspection", response_model=Resp)
def list_inspection(receipt_id: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.QualityInspection).filter(models.QualityInspection.is_deleted == 0)
    if receipt_id:
        q = q.filter(models.QualityInspection.receipt_id == receipt_id)
    return Resp(data=to_list(q.all()))


# ---------- 批次 ----------
@router.get("/batches", response_model=Resp)
def list_batches(project_id: int = None, customer_id: int = None, batch_no: str = None,
                 db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Batch).filter(models.Batch.is_deleted == 0)
    if project_id:
        q = q.filter(models.Batch.project_id == project_id)
    if customer_id:
        q = q.filter(models.Batch.customer_id == customer_id)
    if batch_no:
        q = q.filter(models.Batch.batch_no == batch_no)
    return Resp(data=to_list(q.order_by(models.Batch.id.desc()).all()))
