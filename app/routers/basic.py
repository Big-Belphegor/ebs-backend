from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import ProjectIn, CustomerIn, Resp
from ..auth import get_current_user
from .. import models
from ..utils import to_dict, to_list

router = APIRouter(prefix="/basic", tags=["基础数据"])


def _code_available(db, model, code: str, exclude_id: int = None) -> bool:
    """编码唯一性只在未删除记录之间校验，已逻辑删除的记录不占用编码。"""
    q = db.query(model).filter(model.code == code, model.is_deleted == 0)
    if exclude_id is not None:
        q = q.filter(model.id != exclude_id)
    return q.first() is None


def _validate_customer(db, customer_id):
    if customer_id is None:
        return
    c = db.query(models.Customer).filter(
        models.Customer.id == customer_id, models.Customer.is_deleted == 0
    ).first()
    if not c:
        raise HTTPException(status_code=400, detail=f"关联甲方不存在（ID={customer_id}）")


def _validate_project_ids(db, project_ids):
    if not project_ids:
        return
    if len(set(project_ids)) != len(project_ids):
        raise HTTPException(status_code=400, detail="关联项目ID不可重复")
    count = db.query(models.Project).filter(
        models.Project.id.in_(project_ids), models.Project.is_deleted == 0
    ).count()
    if count != len(project_ids):
        raise HTTPException(status_code=400, detail="关联项目ID存在无效值")


# ---------- 项目 ----------
@router.get("/projects", response_model=Resp)
def list_projects(status: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Project).filter(models.Project.is_deleted == 0)
    if status is not None:
        q = q.filter(models.Project.status == status)
    return Resp(data=to_list(q.all()))


@router.post("/projects", response_model=Resp)
def create_project(payload: ProjectIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if not _code_available(db, models.Project, payload.code):
        raise HTTPException(status_code=400, detail="项目编码已存在")
    _validate_customer(db, payload.customer_id)
    p = models.Project(**payload.model_dump())
    db.add(p); db.commit(); db.refresh(p)
    return Resp(data=to_dict(p))


@router.put("/projects/{pid}", response_model=Resp)
def update_project(pid: int, payload: ProjectIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(models.Project).filter(models.Project.id == pid, models.Project.is_deleted == 0).first()
    if not p:
        raise HTTPException(status_code=404, detail="项目不存在")
    if not _code_available(db, models.Project, payload.code, exclude_id=pid):
        raise HTTPException(status_code=400, detail="项目编码已存在")
    _validate_customer(db, payload.customer_id)
    for k, v in payload.model_dump().items():
        setattr(p, k, v)
    db.commit(); db.refresh(p)
    return Resp(data=to_dict(p))


@router.delete("/projects/{pid}", response_model=Resp)
def delete_project(pid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(models.Project).filter(models.Project.id == pid, models.Project.is_deleted == 0).first()
    if not p:
        raise HTTPException(status_code=404, detail="项目不存在")
    # 逻辑删除：保留历史单据可追溯，同时改写编码释放唯一约束，允许新增项目复用同一编码
    p.code = f"{p.code}#deleted#{p.id}"
    p.is_deleted = 1
    db.commit()
    return Resp()


# ---------- 甲方 ----------
@router.get("/customers", response_model=Resp)
def list_customers(status: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Customer).filter(models.Customer.is_deleted == 0)
    if status is not None:
        q = q.filter(models.Customer.status == status)
    return Resp(data=to_list(q.all()))


@router.post("/customers", response_model=Resp)
def create_customer(payload: CustomerIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if not _code_available(db, models.Customer, payload.code):
        raise HTTPException(status_code=400, detail="甲方编码已存在")
    _validate_project_ids(db, payload.project_ids)
    c = models.Customer(**payload.model_dump())
    db.add(c); db.commit(); db.refresh(c)
    return Resp(data=to_dict(c))


@router.put("/customers/{cid}", response_model=Resp)
def update_customer(cid: int, payload: CustomerIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = db.query(models.Customer).filter(models.Customer.id == cid, models.Customer.is_deleted == 0).first()
    if not c:
        raise HTTPException(status_code=404, detail="甲方不存在")
    if not _code_available(db, models.Customer, payload.code, exclude_id=cid):
        raise HTTPException(status_code=400, detail="甲方编码已存在")
    _validate_project_ids(db, payload.project_ids)
    for k, v in payload.model_dump().items():
        setattr(c, k, v)
    db.commit(); db.refresh(c)
    return Resp(data=to_dict(c))


@router.delete("/customers/{cid}", response_model=Resp)
def delete_customer(cid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = db.query(models.Customer).filter(models.Customer.id == cid, models.Customer.is_deleted == 0).first()
    if not c:
        raise HTTPException(status_code=404, detail="甲方不存在")
    c.code = f"{c.code}#deleted#{c.id}"
    c.is_deleted = 1
    db.commit()
    return Resp()
