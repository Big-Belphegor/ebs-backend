from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import (
    CustomerMaterialIn, InternalMaterialIn, MappingIn, MappingBatchIn, ProcessRouteIn, Resp
)
from ..auth import get_current_user, require_access, ROLE_WAREHOUSE, ROLE_VIEWER
from .. import models
from ..utils import to_dict, to_list

# 物料/映射/工艺：仅管理员可写；仓储/查看角色只读（供仓储作业下拉选择）
router = APIRouter(
    prefix="/materials", tags=["物料与映射"],
    dependencies=[Depends(require_access(read_roles={ROLE_WAREHOUSE, ROLE_VIEWER}))],
)


# ---------- 客户物料 ----------
@router.get("/customer", response_model=Resp)
def list_customer_material(customer_id: int = None, keyword: str = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.CustomerMaterial).filter(models.CustomerMaterial.is_deleted == 0)
    if customer_id:
        q = q.filter(models.CustomerMaterial.customer_id == customer_id)
    if keyword:
        q = q.filter(models.CustomerMaterial.name.like(f"%{keyword}%") | models.CustomerMaterial.code.like(f"%{keyword}%"))
    return Resp(data=to_list(q.all()))


@router.post("/customer", response_model=Resp)
def create_customer_material(payload: CustomerMaterialIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if db.query(models.CustomerMaterial).filter(
        models.CustomerMaterial.customer_id == payload.customer_id,
        models.CustomerMaterial.code == payload.code,
    ).first():
        raise HTTPException(status_code=400, detail="该甲方下物料编码已存在")
    m = models.CustomerMaterial(**payload.model_dump())
    db.add(m); db.commit(); db.refresh(m)
    return Resp(data=to_dict(m))


@router.put("/customer/{mid}", response_model=Resp)
def update_customer_material(mid: int, payload: CustomerMaterialIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    m = db.query(models.CustomerMaterial).filter(models.CustomerMaterial.id == mid, models.CustomerMaterial.is_deleted == 0).first()
    if not m:
        raise HTTPException(status_code=404, detail="客户物料不存在")
    for k, v in payload.model_dump().items():
        setattr(m, k, v)
    db.commit(); db.refresh(m)
    return Resp(data=to_dict(m))


@router.delete("/customer/{mid}", response_model=Resp)
def delete_customer_material(mid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    m = db.query(models.CustomerMaterial).filter(models.CustomerMaterial.id == mid).first()
    if not m:
        raise HTTPException(status_code=404, detail="客户物料不存在")
    m.is_deleted = 1
    db.commit()
    return Resp()


# ---------- 内部物料 ----------
@router.get("/internal", response_model=Resp)
def list_internal_material(category: str = None, keyword: str = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.InternalMaterial).filter(models.InternalMaterial.is_deleted == 0)
    if category:
        q = q.filter(models.InternalMaterial.category == category)
    if keyword:
        q = q.filter(models.InternalMaterial.name.like(f"%{keyword}%") | models.InternalMaterial.code.like(f"%{keyword}%"))
    return Resp(data=to_list(q.all()))


@router.post("/internal", response_model=Resp)
def create_internal_material(payload: InternalMaterialIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if db.query(models.InternalMaterial).filter(models.InternalMaterial.code == payload.code).first():
        raise HTTPException(status_code=400, detail="内部编码已存在")
    m = models.InternalMaterial(**payload.model_dump())
    db.add(m); db.commit(); db.refresh(m)
    return Resp(data=to_dict(m))


@router.put("/internal/{mid}", response_model=Resp)
def update_internal_material(mid: int, payload: InternalMaterialIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    m = db.query(models.InternalMaterial).filter(models.InternalMaterial.id == mid, models.InternalMaterial.is_deleted == 0).first()
    if not m:
        raise HTTPException(status_code=404, detail="内部物料不存在")
    for k, v in payload.model_dump().items():
        setattr(m, k, v)
    db.commit(); db.refresh(m)
    return Resp(data=to_dict(m))


@router.delete("/internal/{mid}", response_model=Resp)
def delete_internal_material(mid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    m = db.query(models.InternalMaterial).filter(models.InternalMaterial.id == mid).first()
    if not m:
        raise HTTPException(status_code=404, detail="内部物料不存在")
    m.is_deleted = 1
    db.commit()
    return Resp()


# ---------- 映射 ----------
@router.get("/mappings", response_model=Resp)
def list_mappings(customer_material_id: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.MaterialMapping).filter(models.MaterialMapping.is_deleted == 0)
    if customer_material_id:
        q = q.filter(models.MaterialMapping.customer_material_id == customer_material_id)
    return Resp(data=to_list(q.all()))


@router.post("/mappings", response_model=Resp)
def create_mapping(payload: MappingIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if payload.mapping_type not in ("one2one", "many2one"):
        raise HTTPException(status_code=400, detail="映射类型必须为 one2one 或 many2one")
    if payload.mapping_type == "many2one" and not payload.group_key:
        raise HTTPException(status_code=400, detail="多对一映射必须指定 group_key")
    m = models.MaterialMapping(**payload.model_dump())
    db.add(m); db.commit(); db.refresh(m)
    return Resp(data=to_dict(m))


@router.post("/mappings/batch", response_model=Resp)
def batch_mapping(payload: MappingBatchIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    count = 0
    for item in payload.items:
        m = models.MaterialMapping(**item.model_dump())
        db.add(m)
        count += 1
    db.commit()
    return Resp(data={"created": count})


@router.delete("/mappings/{mid}", response_model=Resp)
def delete_mapping(mid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    m = db.query(models.MaterialMapping).filter(models.MaterialMapping.id == mid).first()
    if not m:
        raise HTTPException(status_code=404, detail="映射不存在")
    m.is_deleted = 1
    db.commit()
    return Resp()


# ---------- 工艺路线 ----------
@router.get("/routes", response_model=Resp)
def list_routes(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return Resp(data=to_list(db.query(models.ProcessRoute).filter(models.ProcessRoute.is_deleted == 0).all()))


@router.post("/routes", response_model=Resp)
def create_route(payload: ProcessRouteIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    r = models.ProcessRoute(**payload.model_dump())
    db.add(r); db.commit(); db.refresh(r)
    return Resp(data=to_dict(r))


@router.put("/routes/{rid}", response_model=Resp)
def update_route(rid: int, payload: ProcessRouteIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    r = db.query(models.ProcessRoute).filter(models.ProcessRoute.id == rid, models.ProcessRoute.is_deleted == 0).first()
    if not r:
        raise HTTPException(status_code=404, detail="工艺路线不存在")
    for k, v in payload.model_dump().items():
        setattr(r, k, v)
    db.commit(); db.refresh(r)
    return Resp(data=to_dict(r))


@router.delete("/routes/{rid}", response_model=Resp)
def delete_route(rid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    r = db.query(models.ProcessRoute).filter(models.ProcessRoute.id == rid).first()
    if not r:
        raise HTTPException(status_code=404, detail="工艺路线不存在")
    r.is_deleted = 1
    db.commit()
    return Resp()
