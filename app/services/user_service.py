"""用户管理用例（服务层）。

架构分层（端点 → 服务 → 仓储）：
- 端点层（``app/api/endpoints/auth.py``）只做 HTTP 编排
- 服务层（本模块）承载业务规则：密码强度、用户名冲突、最后管理员保护
- 数据层（``app/db`` 侧的 ORM）由本模块调用，不外泄 ORM 对象

对外只暴露**脱离会话的只读快照**（``UserSnapshot`` / ``UserAuthSnapshot``），
避免 ORM 对象在会话关闭后被继续访问。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.auth import (
    get_password_hash,
    validate_password,
    verify_password,
)


@dataclass(frozen=True)
class UserSnapshot:
    """用户公开资料快照（不含密码哈希）。"""

    id: int
    name: str
    email: Optional[str] = None
    is_active: bool = True
    is_superuser: bool = False
    avatar: Optional[str] = None
    permissions: Dict[str, Any] = field(default_factory=dict)
    settings: Dict[str, Any] = field(default_factory=dict)
    is_default_password: bool = False
    created_at: Optional[str] = None
    password_changed_at: Optional[str] = None
    last_login_at: Optional[str] = None

    @classmethod
    def build(cls, user: Any) -> "UserSnapshot":
        """从 ORM 对象构造快照。"""
        return cls(
            id=user.id,
            name=user.name,
            email=user.email,
            is_active=bool(user.is_active),
            is_superuser=bool(user.is_superuser),
            avatar=user.avatar,
            permissions=dict(user.permissions or {}),
            settings=dict(user.settings or {}),
            is_default_password=bool(user.is_default_password),
            created_at=user.created_at.isoformat() if user.created_at else None,
            password_changed_at=(
                user.password_changed_at.isoformat() if user.password_changed_at else None
            ),
            last_login_at=(
                user.last_login_at.isoformat() if user.last_login_at else None
            ),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email or "",
            "is_active": self.is_active,
            "is_superuser": self.is_superuser,
            "avatar": self.avatar or "",
            "permissions": self.permissions,
            "settings": self.settings,
            "is_default_password": self.is_default_password,
            "created_at": self.created_at,
            "password_changed_at": self.password_changed_at,
            "last_login_at": self.last_login_at,
        }


@dataclass(frozen=True)
class UserAuthSnapshot:
    """仅供认证链使用的凭据快照。"""

    user: UserSnapshot
    hashed_password: str

    @property
    def name(self) -> str:
        return self.user.name

    @property
    def is_active(self) -> bool:
        return self.user.is_active

    @property
    def is_superuser(self) -> bool:
        return self.user.is_superuser


class UserService:
    """用户管理用例集合。"""

    # ---------- 认证 ----------

    def authenticate(self, name: str, password: str) -> Optional[UserSnapshot]:
        """校验用户名密码。

        Args:
            name: 用户名。
            password: 明文密码。

        Returns:
            成功返回用户快照；失败返回 None。
        """
        from app.core.database import session_scope
        from app.models import User as UserModel

        with session_scope() as session:
            user = session.query(UserModel).filter_by(name=name).first()
            if user is None or not user.is_active:
                return None
            if not verify_password(password, user.hashed_password):
                return None
            return UserSnapshot.build(user)

    def get_by_name(self, name: str) -> Optional[UserSnapshot]:
        """按用户名读取用户快照。"""
        from app.core.database import session_scope
        from app.models import User as UserModel

        with session_scope() as session:
            user = session.query(UserModel).filter_by(name=name).first()
            return UserSnapshot.build(user) if user else None

    def get_by_id(self, user_id: int) -> Optional[UserSnapshot]:
        """按主键读取用户快照。"""
        from app.core.database import session_scope
        from app.models import User as UserModel

        with session_scope() as session:
            user = session.get(UserModel, user_id)
            return UserSnapshot.build(user) if user else None

    def list(self) -> List[UserSnapshot]:
        """列出全部用户快照。"""
        from app.core.database import session_scope
        from app.models import User as UserModel

        with session_scope() as session:
            users = session.query(UserModel).order_by(UserModel.id).all()
            return [UserSnapshot.build(u) for u in users]

    def count(self) -> int:
        """用户总数。"""
        from app.core.database import session_scope
        from app.models import User as UserModel

        with session_scope() as session:
            return session.query(UserModel).count()

    # ---------- 写入 ----------

    def create(
        self,
        name: str,
        password: str,
        email: Optional[str] = None,
        is_superuser: bool = False,
    ) -> Dict[str, Any]:
        """创建用户。"""
        from app.core.database import session_scope
        from app.models import User as UserModel

        if not name or not name.strip():
            return {"ok": False, "message": "用户名不能为空"}
        error = validate_password(password)
        if error:
            return {"ok": False, "message": error}

        with session_scope() as session:
            exists = session.query(UserModel).filter_by(name=name.strip()).first()
            if exists is not None:
                return {"ok": False, "message": "用户名已存在"}
            user = UserModel(
                name=name.strip(),
                email=email,
                hashed_password=get_password_hash(password),
                is_active=True,
                is_superuser=is_superuser,
                is_default_password=False,
            )
            session.add(user)
            session.flush()
            snapshot = UserSnapshot.build(user)
        return {"ok": True, "message": f"已创建用户 {snapshot.name}", "data": snapshot}

    def update(self, name: str, **fields: Any) -> Dict[str, Any]:
        """更新用户资料（不含密码）。"""
        from app.core.database import session_scope
        from app.models import User as UserModel

        allowed = ("email", "is_active", "is_superuser", "avatar", "permissions", "settings")
        with session_scope() as session:
            user = session.query(UserModel).filter_by(name=name).first()
            if user is None:
                return {"ok": False, "message": "用户不存在"}
            # 🔴 不能把最后一个管理员降级或停用，否则系统再没人能进管理页
            if user.is_superuser:
                admins = session.query(UserModel).filter_by(is_superuser=True).count()
                if admins <= 1:
                    if fields.get("is_superuser") is False:
                        return {"ok": False, "message": "不能取消最后一个管理员"}
                    if fields.get("is_active") is False:
                        return {"ok": False, "message": "不能停用最后一个管理员"}
            for key in allowed:
                if key in fields and fields[key] is not None:
                    setattr(user, key, fields[key])
            session.flush()
            snapshot = UserSnapshot.build(user)
        return {"ok": True, "message": "已更新", "data": snapshot}

    def delete(self, name: str) -> Dict[str, Any]:
        """删除用户（不能删光最后一个管理员）。"""
        from app.core.database import session_scope
        from app.models import User as UserModel

        with session_scope() as session:
            user = session.query(UserModel).filter_by(name=name).first()
            if user is None:
                return {"ok": False, "message": "用户不存在"}
            if user.is_superuser:
                admins = session.query(UserModel).filter_by(is_superuser=True).count()
                if admins <= 1:
                    return {"ok": False, "message": "不能删除最后一个管理员"}
            session.delete(user)
        return {"ok": True, "message": f"已删除用户 {name}"}

    def change_password(
        self, name: str, old_password: str, new_password: str
    ) -> Dict[str, Any]:
        """修改密码。

        用户主动改密时强制强度规则；若新密码等于系统预置的初始密码，
        则按初始密码的宽松规则处理（否则用户无法还原成预置密码）。
        """
        from datetime import datetime

        from app.core.auth import resolve_initial_password
        from app.core.database import session_scope
        from app.models import User as UserModel

        strict = new_password != resolve_initial_password()
        error = validate_password(new_password, strict=strict)
        if error:
            return {"ok": False, "message": error}

        with session_scope() as session:
            user = session.query(UserModel).filter_by(name=name).first()
            if user is None:
                return {"ok": False, "message": "用户不存在"}
            if not verify_password(old_password, user.hashed_password):
                return {"ok": False, "message": "原密码不正确"}
            user.hashed_password = get_password_hash(new_password)
            user.is_default_password = False
            user.password_changed_at = datetime.now()
        return {"ok": True, "message": "密码已修改"}

    def reset_password(self, name: str, new_password: str) -> Dict[str, Any]:
        """管理员重置某个用户的密码（不需要原密码）。"""
        from datetime import datetime

        from app.core.database import session_scope
        from app.models import User as UserModel

        error = validate_password(new_password)
        if error:
            return {"ok": False, "message": error}

        with session_scope() as session:
            user = session.query(UserModel).filter_by(name=name).first()
            if user is None:
                return {"ok": False, "message": "用户不存在"}
            user.hashed_password = get_password_hash(new_password)
            # 管理员设置的是临时密码：标记为初始密码，用户后续可自行修改
            user.is_default_password = True
            user.password_changed_at = datetime.now()
        return {"ok": True, "message": f"已重置 {name} 的密码"}

    def record_login(self, name: str) -> None:
        """记录最后登录时间。"""
        from datetime import datetime

        from app.core.database import session_scope
        from app.models import User as UserModel

        try:
            with session_scope() as session:
                user = session.query(UserModel).filter_by(name=name).first()
                if user is not None:
                    user.last_login_at = datetime.now()
        except Exception:
            pass


# 全局服务实例
user_service = UserService()
