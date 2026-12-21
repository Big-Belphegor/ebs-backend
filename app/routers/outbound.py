from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import OutboundIn, Resp
from ..auth import get_current_user
from .. import models
from ..utils import to_dict, to_list, gen_no, ensure_project_active

router = APIRouter(prefix="/outbound", tags=["出库"])


@router.get("/orders", response_model=Resp)
def list_orders(project_id: int = None, customer_id: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.OutboundOrder).filter(models.OutboundOrder.is_deleted == 0)
    if project_id:
        q = q.filter(models.OutboundOrder.project_id == project_id)
    if customer_id:
        q = q.filter(models.OutboundOrder.customer_id == customer_id)
    return Resp(data=to_list(q.order_by(models.OutboundOrder.id.desc()).all()))


@router.get("/orders/{oid}", response_model=Resp)
def get_order(oid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    o = db.query(models.OutboundOrder).filter(models.OutboundOrder.id == oid).first()
    if not o:
        raise HTTPException(status_code=404, detail="出库单不存在")
    data = to_dict(o)
    details = db.query(models.OutboundDetail).filter(models.OutboundDetail.outbound_id == oid).all()
    detail_list = to_list(details)

    # 明细展示字段升级：内部物料ID -> 内部物料名称，库位ID -> 库位Code
    im_ids = {d.internal_material_id for d in details}
    loc_ids = {d.location_id for d in details}
    im_names = {}
    loc_codes = {}
    if im_ids:
        im_names = {
            m.id: m.name
            for m in db.query(models.InternalMaterial)
            .filter(models.InternalMaterial.id.in_(im_ids), models.InternalMaterial.is_deleted == 0)
            .all()
        }
    if loc_ids:
        loc_codes = {
            l.id: l.code
            for l in db.query(models.Location)
            .filter(models.Location.id.in_(loc_ids), models.Location.is_deleted == 0)
            .all()
        }
    for d in detail_list:
        d["internal_material_name"] = im_names.get(d["internal_material_id"], "")
        d["location_code"] = loc_codes.get(d["location_id"], "")

    data["details"] = detail_list
    return Resp(data=data)


@router.post("/orders", response_model=Resp)
def create_order(payload: OutboundIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """
    创建出库单并自动跨批次混拣：
    - partial：按传入明细数量分配
    - full：按该客户+项目下全部可用库存出库
    分配规则：按批次先到先出（FIFO），逐批扣减 available_qty，记录每笔来源批次用于追溯。
    """
    ensure_project_active(db, payload.project_id)
    order = models.OutboundOrder(
        outbound_no=gen_no(db, models.OutboundOrder, "OUT", "outbound_no"),
        project_id=payload.project_id, customer_id=payload.customer_id,
        type=payload.type, status="created", remark=payload.remark,
    )
    db.add(order); db.flush()

    allocations = []
    for item in payload.items:
        need = Decimal(str(item.qty))
        # 查询该内部物料、客户、项目下可用库存，按批次到货日 FIFO
        invs = (
            db.query(models.Inventory)
            .join(models.Batch, models.Inventory.batch_id == models.Batch.id)
            .filter(
                models.Inventory.internal_material_id == item.internal_material_id,
                models.Inventory.customer_id == payload.customer_id,
                models.Inventory.project_id == payload.project_id,
                models.Inventory.available_qty > 0,
                models.Inventory.is_deleted == 0,
            )
            .order_by(models.Batch.receive_date, models.Batch.id)
            .all()
        )
        total_available = sum((i.available_qty or 0) for i in invs)
        if Decimal(str(total_available)) < need:
            raise HTTPException(status_code=400, detail=f"内部物料 {item.internal_material_id} 可用量不足：可用 {total_available}，需要 {need}")

        remain = need
        for inv in invs:
            if remain <= 0:
                break
            take = min(inv.available_qty, remain)
            inv.available_qty -= take
            remain -= take
            detail = models.OutboundDetail(
                outbound_id=order.id, batch_id=inv.batch_id,
                internal_material_id=item.internal_material_id, location_id=inv.location_id, qty=take,
            )
            db.add(detail); db.flush()
            allocations.append(to_dict(detail))

    db.commit()
    return Resp(data={"outbound_id": order.id, "outbound_no": order.outbound_no, "allocations": allocations})


@router.post("/orders/{oid}/check", response_model=Resp)
def check_order(oid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    o = db.query(models.OutboundOrder).filter(models.OutboundOrder.id == oid).first()
    if not o:
        raise HTTPException(status_code=404, detail="出库单不存在")
    if o.status not in ("created", "picking"):
        raise HTTPException(status_code=400, detail="出库单状态不允许复核")
    o.status = "checked"
    db.commit()
    return Resp(data={"status": o.status})


@router.post("/orders/{oid}/ship", response_model=Resp)
def ship_order(oid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """发运：核对后扣减在库数量，更新状态。"""
    o = db.query(models.OutboundOrder).filter(models.OutboundOrder.id == oid).first()
    if not o:
        raise HTTPException(status_code=404, detail="出库单不存在")
    if o.status not in ("created", "checked"):
        raise HTTPException(status_code=400, detail="出库单状态不允许发运")

    details = db.query(models.OutboundDetail).filter(models.OutboundDetail.outbound_id == oid).all()
    for d in details:
        inv = db.query(models.Inventory).filter(
            models.Inventory.batch_id == d.batch_id, models.Inventory.location_id == d.location_id
        ).first()
        if inv:
            inv.qty -= d.qty
            if inv.qty <= 0 and inv.available_qty <= 0:
                db.delete(inv)

    # 更新批次状态
    batch_ids = {d.batch_id for d in details}
    for bid in batch_ids:
        b = db.query(models.Batch).filter(models.Batch.id == bid).first()
        if b:
            b.status = "shipped"

    o.status = "shipped"
    db.commit()
    return Resp(data={"status": o.status})


@router.post("/orders/{oid}/withdraw", response_model=Resp)
def withdraw_order(oid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """撤回：发运前终止出库，将已占用的可用量回补库存，单据保留并以状态体现。"""
    o = db.query(models.OutboundOrder).filter(models.OutboundOrder.id == oid).first()
    if not o:
        raise HTTPException(status_code=404, detail="出库单不存在")
    if o.status not in ("created", "checked"):
        raise HTTPException(status_code=400, detail="出库单状态不允许撤回（仅未发运单据可撤回）")

    details = db.query(models.OutboundDetail).filter(models.OutboundDetail.outbound_id == oid).all()
    restored = 0.0
    for d in details:
        inv = db.query(models.Inventory).filter(
            models.Inventory.batch_id == d.batch_id,
            models.Inventory.location_id == d.location_id,
            models.Inventory.is_deleted == 0,
        ).first()
        if inv:
            inv.available_qty += d.qty
            restored += float(d.qty)

    o.status = "withdrawn"
    db.add(models.OperationLog(
        user_id=user.id,
        module="outbound",
        action="withdraw",
        detail={"outbound_id": o.id, "outbound_no": o.outbound_no, "restored_qty": restored},
    ))
    db.commit()
    return Resp(data={"status": o.status, "restored_qty": restored})
