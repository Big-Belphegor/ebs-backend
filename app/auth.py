from datetime import datetime, timedelta
from typing import Iterable, Optional
from jose import JWTError, jwt
import bcrypt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from .config import settings
from .database import get_db
from . import models

oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"{settings.API_PREFIX}/auth/login")

# 角色定义：仅保留管理员、仓储、查看三种角色
ROLE_ADMIN = "admin"
ROLE_WAREHOUSE = "warehouse"
ROLE_VIEWER = "viewer"
VALID_ROLES = {ROLE_ADMIN, ROLE_WAREHOUSE, ROLE_VIEWER}


def _bytes(plain: str) -> bytes:
    return plain.encode("utf-8")[:72]


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_bytes(plain), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(_bytes(plain), bcrypt.gensalt()).decode("utf-8")


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> models.User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效或过期的凭证",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    user = db.query(models.User).filter(models.User.id == int(user_id), models.User.is_deleted == 0).first()
    if user is None:
        raise credentials_exception
    if user.status != 1:
        raise HTTPException(status_code=403, detail="用户已停用")
    if user.role not in VALID_ROLES:
        raise HTTPException(status_code=403, detail="角色无效或已移除")
    return user


def require_roles(*roles: str):
    def checker(user: models.User = Depends(get_current_user)) -> models.User:
        if user.role not in roles and user.role != ROLE_ADMIN:
            raise HTTPException(status_code=403, detail="权限不足")
        return user
    return checker


def require_access(read_roles: Iterable[str] = (), write_roles: Iterable[str] = ()):
    """按角色限制接口访问，admin 始终放行。

    GET/HEAD/OPTIONS 按 read_roles 校验，其余写操作按 write_roles 校验。
    用于批量挂载到 Router 的 dependencies 上。
    """
    read_set, write_set = set(read_roles), set(write_roles)

    def checker(request: Request, user: models.User = Depends(get_current_user)) -> models.User:
        if user.role == ROLE_ADMIN:
            return user
        allowed = write_set if request.method not in ("GET", "HEAD", "OPTIONS") else read_set
        if user.role in allowed:
            return user
        raise HTTPException(status_code=403, detail="权限不足")
    return checker


def cleanup_invalid_roles(db: Session) -> int:
    """逻辑删除已废弃角色（如 processor）的用户，并改写账号释放唯一约束。"""
    removed = 0
    for u in db.query(models.User).filter(models.User.is_deleted == 0).all():
        if u.role not in VALID_ROLES:
            u.username = f"{u.username}#deleted#{u.id}"
            u.is_deleted = 1
            removed += 1
    if removed:
        db.commit()
    return removed


def visible_project_ids(user: models.User) -> Optional[list]:
    """返回用户可见的项目ID列表；None 表示全部项目。"""
    if user.role == ROLE_ADMIN:
        return None
    return user.project_ids
