from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import ShelveIn, Resp
from ..auth import get_current_user
from .. import models
from ..utils import to_dict, to_list

router = APIRouter(prefix="/inventory", tags=["库存与库位"])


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
                   db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Inventory).filter(models.Inventory.is_deleted == 0)
    if internal_material_id:
        q = q.filter(models.Inventory.internal_material_id == internal_material_id)
    if project_id:
        q = q.filter(models.Inventory.project_id == project_id)
    if customer_id:
        q = q.filter(models.Inventory.customer_id == customer_id)
    return Resp(data=to_list(q.all()))


@router.post("/shelve", response_model=Resp)
def shelve(payload: ShelveIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """上架：从临时库位转移到目标库位，可分批上架。"""
    inv = db.query(models.Inventory).filter(
        models.Inventory.batch_id == payload.batch_id,
        models.Inventory.location_id == (db.query(models.Location).filter(models.Location.code == "TEMP").first().id
                                         if db.query(models.Location).filter(models.Location.code == "TEMP").first() else -1),
        models.Inventory.is_deleted == 0,
    ).first()
    target = db.query(models.Location).filter(models.Location.id == payload.location_id, models.Location.status == 1).first()
    if not target:
        raise HTTPException(status_code=404, detail="目标库位不存在")

    qty = payload.qty
    if inv:
        if qty > inv.qty:
            raise HTTPException(status_code=400, detail="上架数量超过临时库存")
        inv.qty -= qty
        inv.available_qty -= qty
        if inv.qty == 0:
            db.delete(inv)
    else:
        # 已在其他库位，新增一条（同批次可分库位存放）
        src = db.query(models.Inventory).filter(models.Inventory.batch_id == payload.batch_id).first()
        if not src:
            raise HTTPException(status_code=404, detail="批次库存不存在")
        # 从源库位扣减
        if qty > src.available_qty:
            raise HTTPException(status_code=400, detail="可上架数量不足")
        src.qty -= qty; src.available_qty -= qty

    existing = db.query(models.Inventory).filter(
        models.Inventory.batch_id == payload.batch_id,
        models.Inventory.location_id == payload.location_id,
    ).first()
    if existing:
        existing.qty += qty; existing.available_qty += qty
    else:
        src = db.query(models.Inventory).filter(models.Inventory.batch_id == payload.batch_id).first()
        db.add(models.Inventory(
            batch_id=payload.batch_id, internal_material_id=src.internal_material_id,
            customer_id=src.customer_id, project_id=src.project_id,
            location_id=payload.location_id, qty=qty, available_qty=qty, locked_qty=0,
        ))
    db.commit()
    return Resp()


@router.post("/move", response_model=Resp)
def move(payload: dict, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """移库：从源库位转移到目标库位。"""
    from_id = payload.get("from_location_id")
    to_id = payload.get("to_location_id")
    qty = Decimal(str(payload.get("qty")))
    batch_id = payload.get("batch_id")
    src = db.query(models.Inventory).filter(models.Inventory.batch_id == batch_id, models.Inventory.location_id == from_id).first()
    if not src or qty > src.available_qty:
        raise HTTPException(status_code=400, detail="源库位可用数量不足")
    src.qty -= qty; src.available_qty -= qty
    dst = db.query(models.Inventory).filter(models.Inventory.batch_id == batch_id, models.Inventory.location_id == to_id).first()
    if dst:
        dst.qty += qty; dst.available_qty += qty
    else:
        db.add(models.Inventory(
            batch_id=batch_id, internal_material_id=src.internal_material_id,
            customer_id=src.customer_id, project_id=src.project_id,
            location_id=to_id, qty=qty, available_qty=qty, locked_qty=0,
        ))
    db.commit()
    return Resp()
