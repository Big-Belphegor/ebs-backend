from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import ScanParseIn, ScanRecordIn, ScanResolveIn, Resp
from ..auth import get_current_user, require_roles, require_access, ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_VIEWER
from .. import models
from ..utils import to_dict, to_list

router = APIRouter(prefix="/scan", tags=["扫码与兜底"])


@router.post("/parse", response_model=Resp)
def parse(payload: ScanParseIn, db: Session = Depends(get_db),
          user=Depends(require_roles(ROLE_WAREHOUSE))):
    """解析扫码值：先匹配生产批号（盘），再匹配客户物料编码，最后匹配内部物料编码。"""
    code = payload.raw_code.strip()

    # 盘号（生产批号）优先：支持按盘扫码收货、上架、拣货、出库
    batch = db.query(models.Batch).filter(
        models.Batch.spool_no == code, models.Batch.is_deleted == 0
    ).first()
    if batch:
        inv = db.query(models.Inventory).filter(
            models.Inventory.batch_id == batch.id, models.Inventory.is_deleted == 0
        ).first()
        loc = db.query(models.Location).filter(models.Location.id == inv.location_id).first() if inv else None
        return Resp(data={
            "parsed": True, "type": "spool",
            "spool": to_dict(batch),
            "location_code": loc.code if loc else None,
            "available_qty": float(inv.available_qty or 0) if inv else 0.0,
            "scene": payload.scene, "actions": ["shelve", "pick", "outbound"],
        })

    cm = db.query(models.CustomerMaterial).filter(
        models.CustomerMaterial.code == code, models.CustomerMaterial.is_deleted == 0
    ).first()
    if cm:
        mappings = db.query(models.MaterialMapping).filter(
            models.MaterialMapping.customer_material_id == cm.id, models.MaterialMapping.is_deleted == 0
        ).all()
        ims = [to_dict(db.query(models.InternalMaterial).filter(models.InternalMaterial.id == m.internal_material_id).first()) for m in mappings]
        return Resp(data={
            "parsed": True, "type": "customer",
            "material": to_dict(cm), "internal_materials": [i for i in ims if i],
            "scene": payload.scene, "actions": ["receive", "shelve", "pick", "outbound"],
        })

    im = db.query(models.InternalMaterial).filter(
        models.InternalMaterial.code == code, models.InternalMaterial.is_deleted == 0
    ).first()
    if im:
        invs = db.query(models.Inventory).filter(
            models.Inventory.internal_material_id == im.id, models.Inventory.available_qty > 0
        ).all()
        return Resp(data={
            "parsed": True, "type": "internal", "material": to_dict(im),
            "available_qty": float(sum((i.available_qty or 0) for i in invs)),
            "scene": payload.scene, "actions": ["pick", "outbound"],
        })

    return Resp(data={"parsed": False, "type": None, "raw_code": code, "scene": payload.scene})


@router.post("/records", response_model=Resp)
def create_record(payload: ScanRecordIn, db: Session = Depends(get_db),
                  user=Depends(require_roles(ROLE_WAREHOUSE))):
    r = models.ScanRecord(
        raw_code=payload.raw_code, scene=payload.scene, photo_url=payload.photo_url,
        note=payload.note, status="pending", created_by=user.id,
    )
    db.add(r); db.commit(); db.refresh(r)
    return Resp(data={"id": r.id, "status": r.status})


@router.get("/records", response_model=Resp)
def list_records(status: str = None, db: Session = Depends(get_db),
                 user=Depends(require_access(read_roles={ROLE_WAREHOUSE, ROLE_VIEWER}))):
    q = db.query(models.ScanRecord).filter(models.ScanRecord.is_deleted == 0)
    if status:
        q = q.filter(models.ScanRecord.status == status)
    return Resp(data=to_list(q.order_by(models.ScanRecord.id.desc()).all()))


@router.post("/records/{rid}/resolve", response_model=Resp)
def resolve_record(rid: int, payload: ScanResolveIn, db: Session = Depends(get_db),
                   user=Depends(require_roles(ROLE_ADMIN))):
    """兜底处理：为未知标识码手工关联客户物料与内部物料，并补建映射。"""
    r = db.query(models.ScanRecord).filter(models.ScanRecord.id == rid).first()
    if not r:
        raise HTTPException(status_code=404, detail="扫码记录不存在")
    cm = db.query(models.CustomerMaterial).filter(models.CustomerMaterial.id == payload.customer_material_id).first()
    im = db.query(models.InternalMaterial).filter(models.InternalMaterial.id == payload.internal_material_id).first()
    if not cm or not im:
        raise HTTPException(status_code=404, detail="物料不存在")

    existing = db.query(models.MaterialMapping).filter(
        models.MaterialMapping.customer_material_id == cm.id,
        models.MaterialMapping.internal_material_id == im.id,
        models.MaterialMapping.is_deleted == 0,
    ).first()
    if not existing:
        db.add(models.MaterialMapping(
            customer_material_id=cm.id, internal_material_id=im.id,
            coefficient=payload.coefficient, mapping_type="one2one", status=1,
        ))

    # 若该原始码尚未作为客户物料编码存在，则补建客户物料
    if not db.query(models.CustomerMaterial).filter(
        models.CustomerMaterial.customer_id == cm.customer_id, models.CustomerMaterial.code == r.raw_code
    ).first():
        db.add(models.CustomerMaterial(
            customer_id=cm.customer_id, code=r.raw_code,
            name=cm.name + "(兜底补录)", spec=cm.spec, unit=cm.unit, status=1,
        ))

    r.status = "resolved"
    r.parsed = 1
    r.related_id = cm.id
    db.commit()
    return Resp(data={"status": r.status, "customer_material_id": cm.id})
