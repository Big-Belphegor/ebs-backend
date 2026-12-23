from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import LoginIn, Token, UserIn, UserUpdateIn, Resp
from ..auth import (
    ROLE_ADMIN, VALID_ROLES, verify_password, hash_password,
    create_access_token, get_current_user, require_roles,
)
from .. import models
from ..utils import to_dict, to_list

router = APIRouter(prefix="/auth", tags=["认证"])


def _user_dict(u: models.User) -> dict:
    d = to_dict(u)
    d.pop("password_hash", None)
    return d


def _check_username(db: Session, username: str, exclude_id: int = None):
    username = (username or "").strip()
    if not username:
        raise HTTPException(status_code=400, detail="账号不能为空")
    q = db.query(models.User).filter(models.User.username == username, models.User.is_deleted == 0)
    if exclude_id is not None:
        q = q.filter(models.User.id != exclude_id)
    if q.first():
        raise HTTPException(status_code=400, detail="账号已存在")
    return username


def _check_role(role: str):
    if role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail="角色无效，仅支持管理员/仓储/查看")


@router.post("/login", response_model=Token)
def login(payload: LoginIn, db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.username == payload.username, models.User.is_deleted == 0).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="账号或密码错误")
    if user.status != 1:
        raise HTTPException(status_code=403, detail="用户已停用")
    if user.role not in VALID_ROLES:
        raise HTTPException(status_code=403, detail="角色无效或已移除")
    token = create_access_token({"sub": str(user.id)})
    return Token(access_token=token, user=_user_dict(user))


@router.get("/me", response_model=Resp)
def me(user: models.User = Depends(get_current_user)):
    return Resp(data=_user_dict(user))


@router.post("/users", response_model=Resp)
def create_user(payload: UserIn, db: Session = Depends(get_db), _=Depends(require_roles(ROLE_ADMIN))):
    username = _check_username(db, payload.username)
    _check_role(payload.role)
    if not payload.password:
        raise HTTPException(status_code=400, detail="密码不能为空")
    u = models.User(
        username=username, password_hash=hash_password(payload.password),
        real_name=payload.real_name, role=payload.role,
        project_ids=payload.project_ids, status=payload.status,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return Resp(data=_user_dict(u))


@router.get("/users", response_model=Resp)
def list_users(db: Session = Depends(get_db), _=Depends(require_roles(ROLE_ADMIN))):
    users = db.query(models.User).filter(models.User.is_deleted == 0).order_by(models.User.id).all()
    return Resp(data=[_user_dict(u) for u in users])


@router.put("/users/{uid}", response_model=Resp)
def update_user(uid: int, payload: UserUpdateIn, db: Session = Depends(get_db),
                current: models.User = Depends(require_roles(ROLE_ADMIN))):
    u = db.query(models.User).filter(models.User.id == uid, models.User.is_deleted == 0).first()
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")
    data = payload.model_dump(exclude_unset=True)
    if "username" in data:
        data["username"] = _check_username(db, data["username"], exclude_id=uid)
    if "role" in data:
        _check_role(data["role"])
    if u.role == ROLE_ADMIN and data.get("role") not in (None, ROLE_ADMIN):
        raise HTTPException(status_code=400, detail="不能变更管理员账号的角色")
    if u.id == current.id and data.get("status") == 0:
        raise HTTPException(status_code=400, detail="不能停用当前登录账号")
    password = data.pop("password", None)
    if password:
        data["password_hash"] = hash_password(password)
    for k, v in data.items():
        setattr(u, k, v)
    db.commit()
    db.refresh(u)
    return Resp(data=_user_dict(u))


@router.delete("/users/{uid}", response_model=Resp)
def delete_user(uid: int, db: Session = Depends(get_db),
                current: models.User = Depends(require_roles(ROLE_ADMIN))):
    u = db.query(models.User).filter(models.User.id == uid, models.User.is_deleted == 0).first()
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")
    if u.id == current.id:
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")
    if u.role == ROLE_ADMIN:
        raise HTTPException(status_code=400, detail="不能删除管理员账号")
    # 逻辑删除并改写账号，释放唯一约束以允许复用同一账号
    u.username = f"{u.username}#deleted#{u.id}"
    u.is_deleted = 1
    db.commit()
    return Resp()
