from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import ShelveIn, MoveIn, Resp
from ..auth import get_current_user, require_access, ROLE_WAREHOUSE, ROLE_VIEWER
from .. import models
from ..utils import to_dict, to_list, batch_process_progress_map

# 仓储作业：仓储可读写，查看仅可读，管理员全部权限
router = APIRouter(
    prefix="/inventory", tags=["库存与库位"],
    dependencies=[Depends(require_access(
        read_roles={ROLE_WAREHOUSE, ROLE_VIEWER}, write_roles={ROLE_WAREHOUSE},
    ))],
)


def _get_spool_inventory(db: Session, batch_id: int) -> models.Inventory:
    """取某盘的唯一库存记录。一盘一库位，若存在多条说明历史数据需清理。"""
    invs = db.query(models.Inventory).filter(
        models.Inventory.batch_id == batch_id,
        models.Inventory.is_deleted == 0,
    ).all()
    if not invs:
        raise HTTPException(status_code=404, detail="该盘无库存记录")
    if len(invs) > 1:
        raise HTTPException(
            status_code=400,
            detail=f"该盘存在 {len(invs)} 条库位记录，与「一盘一库位」冲突，请先清理历史数据",
        )
    return invs[0]


@router.get("/locations", response_model=Resp)
def list_locations(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return Resp(data=to_list(db.query(models.Location).filter(models.Location.is_deleted == 0, models.Location.code != "TEMP").all()))


@router.post("/locations", response_model=Resp)
def create_location(payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if db.query(models.Location).filter(models.Location.code == payload.get("code")).first():
        raise HTTPException(status_code=400, detail="库位编码已存在")
    loc = models.Location(**payload)
    db.add(loc); db.commit(); db.refresh(loc)
    return Resp(data=to_dict(loc))


@router.get("", response_model=Resp)
def list_inventory(internal_material_id: int = None, project_id: int = None, customer_id: int = None,
                   spool_no: str = None, location_id: int = None,
                   db: Session = Depends(get_db), user=Depends(get_current_user)):
    """按盘查询库存：一盘一行，返回盘号、品类、长度、库位与状态。"""
    q = db.query(models.Inventory).filter(models.Inventory.is_deleted == 0)
    if internal_material_id:
        q = q.filter(models.Inventory.internal_material_id == internal_material_id)
    if project_id:
        q = q.filter(models.Inventory.project_id == project_id)
    if customer_id:
        q = q.filter(models.Inventory.customer_id == customer_id)
    if location_id:
        q = q.filter(models.Inventory.location_id == location_id)
    invs = q.all()

    batch_ids = {i.batch_id for i in invs}
    batches = {
        b.id: b for b in db.query(models.Batch).filter(models.Batch.id.in_(batch_ids)).all()
    } if batch_ids else {}
    if spool_no:
        invs = [i for i in invs if batches.get(i.batch_id) and batches[i.batch_id].spool_no == spool_no]

    loc_ids = {i.location_id for i in invs}
    loc_codes = {
        l.id: l.code for l in db.query(models.Location).filter(models.Location.id.in_(loc_ids)).all()
    } if loc_ids else {}
    im_ids = {i.internal_material_id for i in invs}
    im_names = {
        m.id: m.name for m in db.query(models.InternalMaterial).filter(models.InternalMaterial.id.in_(im_ids)).all()
    } if im_ids else {}
    progress = batch_process_progress_map(db, batch_ids)

    data = []
    for inv in invs:
        b = batches.get(inv.batch_id)
        data.append({
            "id": inv.id,
            "batch_id": inv.batch_id,
            "batch_no": b.batch_no if b else None,
            "spool_no": b.spool_no if b else None,
            "spool_status": b.status if b else None,
            "process_progress": progress.get(inv.batch_id, "unprocessed"),
            "initial_length": float(b.qty) if b and b.qty is not None else None,
            "current_length": float(b.current_length) if b and b.current_length is not None else None,
            "unit": b.unit if b else "m",
            "internal_material_id": inv.internal_material_id,
            "internal_material_name": im_names.get(inv.internal_material_id, ""),
            "customer_id": inv.customer_id,
            "project_id": inv.project_id,
            "location_id": inv.location_id,
            "location_code": loc_codes.get(inv.location_id, ""),
            "qty": float(inv.qty or 0),
            "available_qty": float(inv.available_qty or 0),
            "locked_qty": float(inv.locked_qty or 0),
        })
    return Resp(data=data)


@router.post("/shelve", response_model=Resp)
def shelve(payload: ShelveIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """整盘上架：把盘从临时库位转移到目标库位。一盘不可按数量拆分。"""
    inv = _get_spool_inventory(db, payload.batch_id)
    target = db.query(models.Location).filter(
        models.Location.id == payload.location_id, models.Location.status == 1
    ).first()
    if not target:
        raise HTTPException(status_code=404, detail="目标库位不存在")
    if target.code == "TEMP":
        raise HTTPException(status_code=400, detail="不能上架到临时库位")
    if inv.location_id == target.id:
        raise HTTPException(status_code=400, detail="该盘已在此库位")

    inv.location_id = target.id
    db.commit()
    return Resp()


@router.post("/move", response_model=Resp)
def move(payload: MoveIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """整盘移库：从当前库位转移到目标库位。"""
    inv = _get_spool_inventory(db, payload.batch_id)
    target = db.query(models.Location).filter(
        models.Location.id == payload.to_location_id, models.Location.status == 1
    ).first()
    if not target:
        raise HTTPException(status_code=404, detail="目标库位不存在")
    if target.code == "TEMP":
        raise HTTPException(status_code=400, detail="不能移库到临时库位")
    if inv.location_id == target.id:
        raise HTTPException(status_code=400, detail="该盘已在此库位，无需移库")

    inv.location_id = target.id
    db.commit()
    return Resp()
