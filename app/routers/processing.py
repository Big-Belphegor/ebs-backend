from decimal import Decimal
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import WorkOrderIn, StepIn, FinishIn, Resp
from ..auth import get_current_user, require_access, ROLE_WAREHOUSE, ROLE_VIEWER
from .. import models
from ..utils import to_dict, to_list, gen_no, ensure_project_active

# 仓储作业：仓储可读写，查看仅可读，管理员全部权限
router = APIRouter(
    prefix="/processing", tags=["加工与损耗"],
    dependencies=[Depends(require_access(
        read_roles={ROLE_WAREHOUSE, ROLE_VIEWER}, write_roles={ROLE_WAREHOUSE},
    ))],
)


def _load_spools(db: Session, work_order_id: int):
    """加载工单投料明细，并补齐盘号等展示字段。"""
    details = db.query(models.WorkOrderSpool).filter(
        models.WorkOrderSpool.work_order_id == work_order_id,
        models.WorkOrderSpool.is_deleted == 0,
    ).order_by(models.WorkOrderSpool.id).all()
    batch_ids = {d.batch_id for d in details}
    batches = {
        b.id: b for b in db.query(models.Batch).filter(models.Batch.id.in_(batch_ids)).all()
    } if batch_ids else {}
    rows = []
    for d in details:
        item = to_dict(d)
        b = batches.get(d.batch_id)
        item["spool_no"] = b.spool_no if b else None
        item["batch_no"] = b.batch_no if b else None
        rows.append(item)
    return details, rows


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
    _, rows = _load_spools(db, oid)
    data["spools"] = rows
    data["steps"] = to_list(db.query(models.WorkOrderStep).filter(
        models.WorkOrderStep.work_order_id == oid
    ).order_by(models.WorkOrderStep.seq).all())
    data["losses"] = to_list(db.query(models.LossRecord).filter(
        models.LossRecord.work_order_id == oid, models.LossRecord.is_deleted == 0
    ).all())
    return Resp(data=data)


@router.post("/work-orders", response_model=Resp)
def create_work_order(payload: WorkOrderIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """创建工单（原盘加工、整盘投入）：锁定所选盘的全部可用长度，加工后产出仍在原盘。"""
    ensure_project_active(db, payload.project_id)
    route = db.query(models.ProcessRoute).filter(models.ProcessRoute.id == payload.process_route_id).first()
    if not route:
        raise HTTPException(status_code=404, detail="工艺路线不存在")

    seen = set()
    internal_material_id = None
    total_input = Decimal("0")
    plan = []
    for it in payload.items:
        if it.batch_id in seen:
            raise HTTPException(status_code=400, detail=f"盘 {it.batch_id} 在工单中重复")
        seen.add(it.batch_id)

        batch = db.query(models.Batch).filter(
            models.Batch.id == it.batch_id, models.Batch.is_deleted == 0
        ).first()
        if not batch:
            raise HTTPException(status_code=404, detail=f"盘 {it.batch_id} 不存在")
        if batch.project_id != payload.project_id:
            raise HTTPException(status_code=400, detail=f"盘 {batch.spool_no or batch.batch_no} 不属于该项目")
        if batch.status != "stored":
            raise HTTPException(status_code=400, detail=f"盘 {batch.spool_no or batch.batch_no} 当前状态为 {batch.status}，不可投料")

        inv = db.query(models.Inventory).filter(
            models.Inventory.batch_id == it.batch_id, models.Inventory.is_deleted == 0
        ).first()
        if not inv:
            raise HTTPException(status_code=400, detail=f"盘 {batch.spool_no or batch.batch_no} 无库存记录")

        # 整盘投入：投入长度固定为该盘当前全部可用长度
        input_length = Decimal(str(inv.available_qty or 0))
        if input_length <= 0:
            raise HTTPException(status_code=400, detail=f"盘 {batch.spool_no or batch.batch_no} 可用长度为 0，不可投料")

        if internal_material_id is None:
            internal_material_id = batch.internal_material_id
        elif internal_material_id != batch.internal_material_id:
            raise HTTPException(status_code=400, detail="同一工单的投入盘必须属于同一内部物料")

        plan.append((it, batch, inv, input_length))
        total_input += input_length

    wo = models.WorkOrder(
        order_no=gen_no(db, models.WorkOrder, "WO", "order_no"),
        project_id=payload.project_id, internal_material_id=internal_material_id,
        process_route_id=payload.process_route_id,
        qty=total_input, status="created", handler=payload.handler,
    )
    db.add(wo); db.flush()

    for it, batch, inv, input_length in plan:
        db.add(models.WorkOrderSpool(
            work_order_id=wo.id, batch_id=it.batch_id, input_length=input_length,
        ))
        inv.available_qty -= input_length
        inv.locked_qty = (inv.locked_qty or 0) + input_length
        batch.status = "processing"

    db.commit(); db.refresh(wo)
    return Resp(data={"id": wo.id, "order_no": wo.order_no})


@router.post("/work-orders/{oid}/step", response_model=Resp)
def add_step(oid: int, payload: StepIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    wo = db.query(models.WorkOrder).filter(models.WorkOrder.id == oid).first()
    if not wo:
        raise HTTPException(status_code=404, detail="工单不存在")
    if wo.status == "done":
        raise HTTPException(status_code=400, detail="工单已完工，不可再添加工序")
    step = models.WorkOrderStep(
        work_order_id=oid, batch_id=payload.batch_id, step_name=payload.step_name, seq=payload.seq,
        qty_in=payload.qty_in, qty_out=payload.qty_out, operator=payload.operator, operated_at=datetime.now(),
    )
    db.add(step)
    if wo.status == "created":
        wo.status = "processing"
        wo.start_time = datetime.now()
    db.commit(); db.refresh(step)
    return Resp(data=to_dict(step))


@router.post("/work-orders/{oid}/finish", response_model=Resp)
def finish(oid: int, payload: FinishIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """完工：产出仍归原盘，损耗 = 投入 - 产出 由系统推导并核销。

    严格校验「产出 + 损耗 == 投入」，避免出现未核销的锁定长度。
    """
    wo = db.query(models.WorkOrder).filter(models.WorkOrder.id == oid).first()
    if not wo:
        raise HTTPException(status_code=404, detail="工单不存在")
    if wo.status == "done":
        raise HTTPException(status_code=400, detail="工单已完工")

    details, _ = _load_spools(db, oid)
    if not details:
        raise HTTPException(status_code=400, detail="工单无投料明细")

    detail_by_batch = {d.batch_id: d for d in details}
    submitted = {it.batch_id for it in payload.items}
    missing = [d.batch_id for d in details if d.batch_id not in submitted]
    if missing:
        raise HTTPException(status_code=400, detail=f"以下盘未提交完工长度：{missing}")
    extra = [b for b in submitted if b not in detail_by_batch]
    if extra:
        raise HTTPException(status_code=400, detail=f"以下盘不属于该工单：{extra}")

    # 先整体校验，避免部分写入
    for it in payload.items:
        d = detail_by_batch[it.batch_id]
        if it.output_length > d.input_length:
            raise HTTPException(
                status_code=400,
                detail=f"盘 {it.batch_id} 加工后长度 {it.output_length} 超过投入长度 {d.input_length}",
            )

    total_output = Decimal("0")
    total_loss = Decimal("0")
    for it in payload.items:
        d = detail_by_batch[it.batch_id]
        loss = d.input_length - it.output_length

        inv = db.query(models.Inventory).filter(
            models.Inventory.batch_id == it.batch_id, models.Inventory.is_deleted == 0
        ).first()
        if not inv:
            raise HTTPException(status_code=400, detail=f"盘 {it.batch_id} 无库存记录，无法完工")

        # 释放投入的锁定量，产出回到可用，损耗从在库长度核销
        inv.locked_qty = (inv.locked_qty or 0) - d.input_length
        inv.available_qty = (inv.available_qty or 0) + it.output_length
        inv.qty = (inv.qty or 0) - loss

        batch = db.query(models.Batch).filter(models.Batch.id == it.batch_id).first()
        if batch:
            batch.current_length = (batch.current_length or 0) - loss
            batch.status = "stored"

        d.output_length = it.output_length
        d.loss_length = loss
        d.reason = it.reason

        if loss > 0:
            db.add(models.LossRecord(
                work_order_id=oid, batch_id=it.batch_id, qty=loss, reason=it.reason,
            ))

        total_output += it.output_length
        total_loss += loss

    wo.output_qty = total_output
    wo.loss_qty = total_loss
    wo.status = "done"
    wo.end_time = datetime.now()
    db.commit(); db.refresh(wo)
    return Resp(data=to_dict(wo))
