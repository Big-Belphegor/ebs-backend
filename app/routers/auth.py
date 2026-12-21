from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..database import get_db
from ..schemas import LoginIn, Token, UserIn, Resp
from ..auth import verify_password, hash_password, create_access_token, get_current_user, require_roles
from .. import models
from ..utils import to_dict, to_list

router = APIRouter(prefix="/auth", tags=["认证"])


@router.post("/login", response_model=Token)
def login(payload: LoginIn, db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.username == payload.username, models.User.is_deleted == 0).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="账号或密码错误")
    if user.status != 1:
        raise HTTPException(status_code=403, detail="用户已停用")
    token = create_access_token({"sub": str(user.id)})
    return Token(access_token=token, user=to_dict(user))


@router.get("/me", response_model=Resp)
def me(user: models.User = Depends(get_current_user)):
    d = to_dict(user)
    d.pop("password_hash", None)
    return Resp(data=d)


@router.post("/users", response_model=Resp)
def create_user(payload: UserIn, db: Session = Depends(get_db), _=Depends(require_roles("admin"))):
    if db.query(models.User).filter(models.User.username == payload.username).first():
        raise HTTPException(status_code=400, detail="账号已存在")
    u = models.User(
        username=payload.username, password_hash=hash_password(payload.password),
        real_name=payload.real_name, role=payload.role,
        project_ids=payload.project_ids, status=payload.status,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return Resp(data=to_dict(u))


@router.get("/users", response_model=Resp)
def list_users(db: Session = Depends(get_db), _=Depends(require_roles("admin"))):
    return Resp(data=to_list(db.query(models.User).filter(models.User.is_deleted == 0).all()))
