from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import OutboundIn, Resp
from ..auth import get_current_user, require_access, ROLE_WAREHOUSE, ROLE_VIEWER
from .. import models
from ..utils import to_dict, to_list, gen_no, ensure_project_active

# 仓储作业：仓储可读写，查看仅可读，管理员全部权限
router = APIRouter(
    prefix="/outbound", tags=["出库"],
    dependencies=[Depends(require_access(
        read_roles={ROLE_WAREHOUSE, ROLE_VIEWER}, write_roles={ROLE_WAREHOUSE},
    ))],
)


def _spool_label(batch) -> str:
    return (batch.spool_no or batch.batch_no) if batch else "未知盘"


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

    # 明细展示字段升级：内部物料ID -> 名称，库位ID -> Code，批号 -> 生产批号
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
    batch_ids = {d.batch_id for d in details}
    batches = {
        b.id: b for b in db.query(models.Batch).filter(models.Batch.id.in_(batch_ids)).all()
    } if batch_ids else {}
    for d in detail_list:
        d["internal_material_name"] = im_names.get(d["internal_material_id"], "")
        d["location_code"] = loc_codes.get(d["location_id"], "")
        b = batches.get(d["batch_id"])
        d["spool_no"] = b.spool_no if b else d.get("spool_no")
        d["batch_no"] = b.batch_no if b else None

    data["details"] = detail_list
    return Resp(data=data)


@router.post("/orders", response_model=Resp)
def create_order(payload: OutboundIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """按盘创建出库单，整盘出库。

    - partial：按传入的盘整盘出库
    - full：该项目+甲方下所有在库盘整盘出库，忽略 items
    不存在一盘仅出库一部分的场景；盘不支持由系统自动拆分，需由业务指定具体盘。
    """
    ensure_project_active(db, payload.project_id)
    if payload.type not in ("partial", "full"):
        raise HTTPException(status_code=400, detail="出库类型必须为 partial 或 full")

    order = models.OutboundOrder(
        outbound_no=gen_no(db, models.OutboundOrder, "OUT", "outbound_no"),
        project_id=payload.project_id, customer_id=payload.customer_id,
        type=payload.type, status="created", remark=payload.remark,
    )
    db.add(order); db.flush()

    # 组装待出库的盘清单：整盘出库，出库长度即该盘全部可用长度
    plan = []
    if payload.type == "full":
        invs = (
            db.query(models.Inventory)
            .filter(
                models.Inventory.customer_id == payload.customer_id,
                models.Inventory.project_id == payload.project_id,
                models.Inventory.available_qty > 0,
                models.Inventory.is_deleted == 0,
            )
            .order_by(models.Inventory.batch_id)
            .all()
        )
        if not invs:
            raise HTTPException(status_code=400, detail="该项目+甲方下没有可出库的盘")
        batch_ids = {i.batch_id for i in invs}
        batches = {b.id: b for b in db.query(models.Batch).filter(models.Batch.id.in_(batch_ids)).all()}
        for inv in invs:
            plan.append((inv, batches.get(inv.batch_id), Decimal(str(inv.available_qty))))
    else:
        if not payload.items:
            raise HTTPException(status_code=400, detail="分批出库必须指定至少一盘")
        seen = set()
        for item in payload.items:
            if item.batch_id in seen:
                raise HTTPException(status_code=400, detail=f"盘 {item.batch_id} 在出库单中重复")
            seen.add(item.batch_id)

            inv = db.query(models.Inventory).filter(
                models.Inventory.batch_id == item.batch_id,
                models.Inventory.is_deleted == 0,
            ).first()
            if not inv:
                raise HTTPException(status_code=404, detail=f"盘 {item.batch_id} 无库存记录")
            if inv.customer_id != payload.customer_id or inv.project_id != payload.project_id:
                raise HTTPException(status_code=400, detail=f"盘 {item.batch_id} 不属于该甲方+项目")
            batch = db.query(models.Batch).filter(models.Batch.id == item.batch_id).first()
            need = Decimal(str(inv.available_qty or 0))
            if need <= 0:
                raise HTTPException(status_code=400, detail=f"盘 {_spool_label(batch)} 可用长度为 0，不可出库")
            if Decimal(str(inv.locked_qty or 0)) > 0:
                raise HTTPException(status_code=400, detail=f"盘 {_spool_label(batch)} 正在加工中，不可出库")
            plan.append((inv, batch, need))

    allocations = []
    for inv, batch, need in plan:
        inv.available_qty -= need
        detail = models.OutboundDetail(
            outbound_id=order.id, batch_id=inv.batch_id,
            spool_no=batch.spool_no if batch else None,
            internal_material_id=inv.internal_material_id, location_id=inv.location_id, qty=need,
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
    """发运：整盘出库，盘从库存移除并标记为已出库。"""
    o = db.query(models.OutboundOrder).filter(models.OutboundOrder.id == oid).first()
    if not o:
        raise HTTPException(status_code=404, detail="出库单不存在")
    if o.status not in ("created", "checked"):
        raise HTTPException(status_code=400, detail="出库单状态不允许发运")

    details = db.query(models.OutboundDetail).filter(models.OutboundDetail.outbound_id == oid).all()
    for d in details:
        inv = db.query(models.Inventory).filter(
            models.Inventory.batch_id == d.batch_id, models.Inventory.is_deleted == 0
        ).first()
        if inv:
            # 整盘出库：库存记录整体移除
            db.delete(inv)
        batch = db.query(models.Batch).filter(models.Batch.id == d.batch_id).first()
        if batch:
            batch.current_length = Decimal("0")
            batch.status = "shipped"

    o.status = "shipped"
    db.commit()
    return Resp(data={"status": o.status})


@router.post("/orders/{oid}/withdraw", response_model=Resp)
def withdraw_order(oid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """撤回：发运前终止出库，将已占用的可用长度回补库存，单据保留并以状态体现。"""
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
