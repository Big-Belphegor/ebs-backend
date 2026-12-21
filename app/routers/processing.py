from decimal import Decimal
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import WorkOrderIn, StepIn, FinishIn, LossIn, Resp
from ..auth import get_current_user
from .. import models
from ..utils import to_dict, to_list, gen_no, ensure_project_active

router = APIRouter(prefix="/processing", tags=["加工与损耗"])


@router.get("/work-orders", response_model=Resp)
def list_work_orders(project_id: int = None, status: str = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.WorkOrder).filter(models.WorkOrder.is_deleted == 0)
    if project_id:
        q = q.filter(models.WorkOrder.project_id == project_id)
    if status:
        q = q.filter(models.WorkOrder.status == status)
    return Resp(data=to_list(q.order_by(models.WorkOrder.id.desc()).all()))


@router.get("/work-orders/{oid}", response_model=Resp)
def get_work_order(oid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    wo = db.query(models.WorkOrder).filter(models.WorkOrder.id == oid).first()
    if not wo:
        raise HTTPException(status_code=404, detail="工单不存在")
    data = to_dict(wo)
    data["steps"] = to_list(db.query(models.WorkOrderStep).filter(models.WorkOrderStep.work_order_id == oid).order_by(models.WorkOrderStep.seq).all())
    data["losses"] = to_list(db.query(models.LossRecord).filter(models.LossRecord.work_order_id == oid).all())
    return Resp(data=data)


@router.post("/work-orders", response_model=Resp)
def create_work_order(payload: WorkOrderIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """创建工单：校验并锁定来源批次库存。"""
    ensure_project_active(db, payload.project_id)
    route = db.query(models.ProcessRoute).filter(models.ProcessRoute.id == payload.process_route_id).first()
    if not route:
        raise HTTPException(status_code=404, detail="工艺路线不存在")

    # 校验可用量
    invs = db.query(models.Inventory).filter(models.Inventory.batch_id.in_(payload.source_batch_ids)).all()
    available = sum((i.available_qty or 0) for i in invs)
    if Decimal(str(available)) < payload.qty:
        raise HTTPException(status_code=400, detail=f"来源批次可用量不足：可用 {available}，需要 {payload.qty}")

    wo = models.WorkOrder(
        order_no=gen_no(db, models.WorkOrder, "WO", "order_no"),
        project_id=payload.project_id, internal_material_id=payload.internal_material_id,
        process_route_id=payload.process_route_id, source_batch_ids=payload.source_batch_ids,
        qty=payload.qty, status="created", handler=payload.handler,
    )
    db.add(wo); db.flush()

    # 锁定库存
    remain = payload.qty
    for inv in invs:
        if remain <= 0:
            break
        take = min(inv.available_qty, remain)
        inv.available_qty -= take
        inv.locked_qty = (inv.locked_qty or 0) + take
        remain -= take

    db.commit(); db.refresh(wo)
    return Resp(data={"id": wo.id, "order_no": wo.order_no})


@router.post("/work-orders/{oid}/step", response_model=Resp)
def add_step(oid: int, payload: StepIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    wo = db.query(models.WorkOrder).filter(models.WorkOrder.id == oid).first()
    if not wo:
        raise HTTPException(status_code=404, detail="工单不存在")
    step = models.WorkOrderStep(
        work_order_id=oid, step_name=payload.step_name, seq=payload.seq,
        qty_in=payload.qty_in, qty_out=payload.qty_out, operator=payload.operator, operated_at=datetime.now(),
    )
    db.add(step)
    if wo.status == "created":
        wo.status = "processing"
        wo.start_time = datetime.now()
    db.commit(); db.refresh(step)
    return Resp(data=to_dict(step))


@router.post("/work-orders/{oid}/loss", response_model=Resp)
def add_loss(oid: int, payload: LossIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    wo = db.query(models.WorkOrder).filter(models.WorkOrder.id == oid).first()
    if not wo:
        raise HTTPException(status_code=404, detail="工单不存在")
    db.add(models.LossRecord(work_order_id=oid, batch_id=payload.batch_id, qty=payload.qty, reason=payload.reason))
    db.commit()
    return Resp()


@router.post("/work-orders/{oid}/finish", response_model=Resp)
def finish(oid: int, payload: FinishIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """完工：产出归原批次，核销损耗，释放剩余锁定。"""
    wo = db.query(models.WorkOrder).filter(models.WorkOrder.id == oid).first()
    if not wo:
        raise HTTPException(status_code=404, detail="工单不存在")
    if wo.status == "done":
        raise HTTPException(status_code=400, detail="工单已完工")

    losses = db.query(models.LossRecord).filter(models.LossRecord.work_order_id == oid).all()
    total_loss = sum((l.qty or 0) for l in losses)
    if payload.output_qty + Decimal(str(total_loss)) > wo.qty:
        raise HTTPException(status_code=400, detail="产出+损耗超过投入数量")

    invs = db.query(models.Inventory).filter(models.Inventory.batch_id.in_(wo.source_batch_ids)).all()
    # 先按损耗核销库存（从锁定量扣减），再把产出的锁定释放回可用
    remain_loss = Decimal(str(total_loss))
    for inv in invs:
        if remain_loss <= 0:
            break
        cut = min(inv.locked_qty or 0, remain_loss)
        inv.locked_qty -= cut
        inv.qty -= cut
        remain_loss -= cut

    remain_out = payload.output_qty
    for inv in invs:
        if remain_out <= 0:
            break
        release = min(inv.locked_qty or 0, remain_out)
        inv.locked_qty -= release
        inv.available_qty += release
        remain_out -= release

    wo.output_qty = payload.output_qty
    wo.status = "done"
    wo.end_time = datetime.now()
    db.commit(); db.refresh(wo)
    return Resp(data=to_dict(wo))
