from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import ProjectIn, CustomerIn, Resp
from ..auth import get_current_user, require_access, ROLE_WAREHOUSE, ROLE_VIEWER
from .. import models
from ..utils import to_dict, to_list

# 基础数据：仅管理员可写；仓储/查看角色只读（供仓储作业下拉选择）
router = APIRouter(
    prefix="/basic", tags=["基础数据"],
    dependencies=[Depends(require_access(read_roles={ROLE_WAREHOUSE, ROLE_VIEWER}))],
)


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


def _customer_dict(db, c):
    """甲方关联项目由项目表动态派生：仅统计在线(status=1)且未删除的项目。

    项目新增/删除/下线/上线后，甲方列表自动同步，无需手工维护。
    """
    d = to_dict(c)
    d["project_ids"] = [
        p.id for p in db.query(models.Project)
        .filter(
            models.Project.customer_id == c.id,
            models.Project.is_deleted == 0,
            models.Project.status == 1,
        )
        .all()
    ]
    return d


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
    return Resp(data=[_customer_dict(db, c) for c in q.all()])


@router.post("/customers", response_model=Resp)
def create_customer(payload: CustomerIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if not _code_available(db, models.Customer, payload.code):
        raise HTTPException(status_code=400, detail="甲方编码已存在")
    data = payload.model_dump()
    data.pop("project_ids", None)  # 关联项目由项目侧派生，不手工存储
    c = models.Customer(**data)
    db.add(c); db.commit(); db.refresh(c)
    return Resp(data=_customer_dict(db, c))


@router.put("/customers/{cid}", response_model=Resp)
def update_customer(cid: int, payload: CustomerIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = db.query(models.Customer).filter(models.Customer.id == cid, models.Customer.is_deleted == 0).first()
    if not c:
        raise HTTPException(status_code=404, detail="甲方不存在")
    if not _code_available(db, models.Customer, payload.code, exclude_id=cid):
        raise HTTPException(status_code=400, detail="甲方编码已存在")
    data = payload.model_dump()
    data.pop("project_ids", None)
    for k, v in data.items():
        setattr(c, k, v)
    db.commit(); db.refresh(c)
    return Resp(data=_customer_dict(db, c))


@router.delete("/customers/{cid}", response_model=Resp)
def delete_customer(cid: int, confirm_name: str = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    c = db.query(models.Customer).filter(models.Customer.id == cid, models.Customer.is_deleted == 0).first()
    if not c:
        raise HTTPException(status_code=404, detail="甲方不存在")

    # 关联项目包含所有未删除项目（含下线），避免留下孤立数据
    linked = db.query(models.Project).filter(
        models.Project.customer_id == cid, models.Project.is_deleted == 0
    ).all()
    if linked:
        if not confirm_name:
            raise HTTPException(
                status_code=409,
                detail=f"该甲方存在 {len(linked)} 个关联项目，请输入甲方名称「{c.name}」确认删除，将同时删除所有关联项目",
            )
        if confirm_name.strip() != c.name.strip():
            raise HTTPException(status_code=400, detail="甲方名称不匹配，删除已取消")
        for p in linked:
            p.code = f"{p.code}#deleted#{p.id}"
            p.is_deleted = 1

    c.code = f"{c.code}#deleted#{c.id}"
    c.is_deleted = 1
    db.commit()
    return Resp(data={"deleted_projects": len(linked)})

