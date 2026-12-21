from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import ProjectIn, CustomerIn, Resp
from ..auth import get_current_user
from .. import models
from ..utils import to_dict, to_list

router = APIRouter(prefix="/basic", tags=["基础数据"])


# ---------- 项目 ----------
@router.get("/projects", response_model=Resp)
def list_projects(status: int = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    q = db.query(models.Project).filter(models.Project.is_deleted == 0)
    if status is not None:
        q = q.filter(models.Project.status == status)
    return Resp(data=to_list(q.all()))


@router.post("/projects", response_model=Resp)
def create_project(payload: ProjectIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if db.query(models.Project).filter(models.Project.code == payload.code).first():
        raise HTTPException(status_code=400, detail="项目编码已存在")
    p = models.Project(**payload.model_dump())
    db.add(p); db.commit(); db.refresh(p)
    return Resp(data=to_dict(p))


@router.put("/projects/{pid}", response_model=Resp)
def update_project(pid: int, payload: ProjectIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(models.Project).filter(models.Project.id == pid, models.Project.is_deleted == 0).first()
    if not p:
        raise HTTPException(status_code=404, detail="项目不存在")
    for k, v in payload.model_dump().items():
        setattr(p, k, v)
    db.commit(); db.refresh(p)
    return Resp(data=to_dict(p))


@router.delete("/projects/{pid}", response_model=Resp)
def delete_project(pid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    p = db.query(models.Project).filter(models.Project.id == pid).first()
    if not p:
        raise HTTPException(status_code=404, detail="项目不存在")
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
    if db.query(models.Customer).filter(models.Customer.code == payload.code).first():
        raise HTTPException(status_code=400, detail="甲方编码已存在")
    c = models.Customer(**payload.model_dump())
    db.add(c); db.commit(); db.refresh(c)
    return Resp(data=to_dict(c))


@router.put("/customers/{cid}", response_model=Resp)
def update_customer(cid: int, payload: CustomerIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = db.query(models.Customer).filter(models.Customer.id == cid, models.Customer.is_deleted == 0).first()
    if not c:
        raise HTTPException(status_code=404, detail="甲方不存在")
    for k, v in payload.model_dump().items():
        setattr(c, k, v)
    db.commit(); db.refresh(c)
    return Resp(data=to_dict(c))


@router.delete("/customers/{cid}", response_model=Resp)
def delete_customer(cid: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = db.query(models.Customer).filter(models.Customer.id == cid).first()
    if not c:
        raise HTTPException(status_code=404, detail="甲方不存在")
    c.is_deleted = 1
    db.commit()
    return Resp()
