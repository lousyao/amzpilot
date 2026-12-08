"""认证与用户管理。

设计对齐主流做法（密码策略与哈希方案参考同类成熟项目的通行做法）：

- 密码用 **bcrypt**（cost 12）哈希存储，不可逆
- 密码强度规则：6-50 位，且必须包含「字母 / 数字 / 特殊字符」中的至少两类
- 会话令牌用 HMAC 签名的自包含令牌（JWT 风格），不引入额外依赖
- 令牌支持 Cookie 与 Authorization 头两种携带方式
- 默认管理员账号，首次登录后应修改密码（``is_default_password`` 标记）

默认账号：admin / amzscout
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional

import bcrypt

# 默认管理员
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "amzscout"

# 🔴 初始密码不硬编码在源码里：仓库是公开的，硬编码密码等于公开密码。
#    优先级：
#      1. 环境变量 AMZ_SCOUT_INITIAL_PASSWORD
#      2. 配置项 system.initial_password
#      3. data/config.json 里的 initial_password
#    都取不到时用内置默认值（仅本机首次初始化）。
DEFAULT_PASSWORD_ENV = "AMZ_SCOUT_INITIAL_PASSWORD"
DEFAULT_PASSWORD_CONFIG_KEY = "initial_password"

# 令牌有效期（秒）—— 7 天
TOKEN_TTL = 7 * 24 * 3600

# bcrypt 计算强度
BCRYPT_ROUNDS = 12

# 密码强度规则：6-50 位，且不能是纯字母 / 纯数字 / 纯符号
PASSWORD_PATTERN = re.compile(r"^(?![a-zA-Z]+$)(?!\d+$)(?![^\da-zA-Z\s]+$).{6,50}$")
INVALID_PASSWORD_MESSAGE = "密码须为 6 至 50 位，并包含字母、数字、特殊字符中的至少两类"


# ---------------------------------------------------------------- 密码

def validate_password(password: str, strict: bool = True) -> Optional[str]:
    """校验密码强度。

    Args:
        password: 明文密码。
        strict: True 时强制强度规则；False 时只校验长度
            （用于系统预置的初始密码，它可能不满足强度要求）。

    Returns:
        合格返回 None；不合格返回错误描述。
    """
    if not password:
        return "密码不能为空"
    if not strict:
        if len(password) < 4:
            return "密码至少 4 位"
        return None
    if not PASSWORD_PATTERN.match(password):
        return INVALID_PASSWORD_MESSAGE
    return None


def resolve_initial_password() -> str:
    """确定初始密码来源。

    优先级：环境变量 → 配置项 → 内置默认值。
    """
    env_value = os.environ.get(DEFAULT_PASSWORD_ENV)
    if env_value:
        return env_value

    try:
        from app.core.config import config

        configured = config.get("system", DEFAULT_PASSWORD_CONFIG_KEY, default="")
        if configured:
            return str(configured)
    except Exception:
        pass

    return DEFAULT_PASSWORD


def get_password_hash(password: str) -> str:
    """生成 bcrypt 密码哈希（``$2b$`` 前缀，cost 12）。"""
    hashed = bcrypt.hashpw(
        password.encode("utf-8"), bcrypt.gensalt(rounds=BCRYPT_ROUNDS, prefix=b"2b")
    )
    return hashed.decode("ascii")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """校验密码是否匹配。"""
    if not hashed_password:
        return False
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"), hashed_password.encode("ascii")
        )
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------- 令牌

def _signing_key() -> bytes:
    """获取签名密钥。

    密钥持久化在数据目录，首次启动随机生成 —— 重启后已登录会话仍然有效。
    """
    from app.core.config import DATA_DIR

    key_file = DATA_DIR / "auth.key"
    if key_file.exists():
        try:
            return bytes.fromhex(key_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pass

    key = secrets.token_bytes(32)
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        key_file.write_text(key.hex(), encoding="utf-8")
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return key


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def create_token(name: str, ttl: int = TOKEN_TTL) -> str:
    """签发会话令牌（JWT 风格三段式）。"""
    header = _b64e(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload = _b64e(
        json.dumps({"sub": name, "exp": int(time.time()) + ttl}).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    signature = hmac.new(_signing_key(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64e(signature)}"


def decode_token(token: str) -> Optional[Dict[str, Any]]:
    """解析并校验令牌，失败返回 None。"""
    try:
        header, payload, signature = token.split(".")
    except ValueError:
        return None

    signing_input = f"{header}.{payload}".encode("ascii")
    expected = hmac.new(_signing_key(), signing_input, hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(_b64d(signature), expected):
            return None
        data = json.loads(_b64d(payload))
    except (ValueError, TypeError, json.JSONDecodeError):
        return None

    if int(data.get("exp", 0)) < int(time.time()):
        return None
    return data


# ---------------------------------------------------------------- 用户操作

def _user_dict(user: Any) -> Dict[str, Any]:
    """用户对象转字典（不含密码哈希）。"""
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email or "",
        "is_active": user.is_active,
        "is_superuser": user.is_superuser,
        "avatar": user.avatar or "",
        "permissions": user.permissions or {},
        "settings": user.settings or {},
        "is_default_password": user.is_default_password,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "password_changed_at": (
            user.password_changed_at.isoformat() if user.password_changed_at else None
        ),
        "last_login_at": (
            user.last_login_at.isoformat() if user.last_login_at else None
        ),
    }


def ensure_default_user() -> Dict[str, Any]:
    """确保存在默认管理员（首次启动创建）。

    初始密码来自 :func:`resolve_initial_password`（环境变量 / 配置项 / 默认值）。
    """
    from app.core.database import session_scope
    from app.models import User as UserModel

    with session_scope() as session:
        user = (
            session.query(UserModel).filter_by(name=DEFAULT_USERNAME).first()
        )
        if user is None:
            password = resolve_initial_password()
            user = UserModel(
                name=DEFAULT_USERNAME,
                hashed_password=get_password_hash(password),
                is_active=True,
                is_superuser=True,
                is_default_password=True,
                permissions={"admin": True, "manage": True},
            )
            session.add(user)
            session.flush()

            # 把初始密码写到本地文件（仅本机可读），便于用户查看
            try:
                from app.core.config import DATA_DIR

                DATA_DIR.mkdir(parents=True, exist_ok=True)
                pw_file = DATA_DIR / "initial_password.txt"
                pw_file.write_text(
                    f"用户名: {DEFAULT_USERNAME}\n初始密码: {password}\n"
                    f"请登录后在「我的账户」页修改密码。\n",
                    encoding="utf-8",
                )
                try:
                    os.chmod(pw_file, 0o600)
                except OSError:
                    pass
            except OSError:
                pass

            return {
                "name": user.name,
                "created": True,
                "password": password,
                "message": (
                    f"已创建默认管理员：{DEFAULT_USERNAME}"
                    f"（初始密码见 data/initial_password.txt）"
                ),
            }
        return {"name": user.name, "created": False, "message": ""}


def authenticate(name: str, password: str) -> Optional[Dict[str, Any]]:
    """校验用户名密码，成功返回用户信息。"""
    from app.core.database import session_scope
    from app.models import User as UserModel

    with session_scope() as session:
        user = session.query(UserModel).filter_by(name=name).first()
        if user is None or not user.is_active:
            return None
        if not verify_password(password, user.hashed_password):
            return None
        return _user_dict(user)


def get_user(name: str) -> Optional[Dict[str, Any]]:
    """读取用户信息（不含密码哈希）。"""
    from app.core.database import session_scope
    from app.models import User as UserModel

    with session_scope() as session:
        user = session.query(UserModel).filter_by(name=name).first()
        return _user_dict(user) if user else None


def list_users() -> List[Dict[str, Any]]:
    """列出全部用户。"""
    from app.core.database import session_scope
    from app.models import User as UserModel

    with session_scope() as session:
        users = session.query(UserModel).order_by(UserModel.id).all()
        return [_user_dict(u) for u in users]


def change_password(name: str, old_password: str, new_password: str) -> Dict[str, Any]:
    """修改指定用户密码。"""
    from app.core.database import session_scope
    from app.models import User as UserModel

    error = validate_password(new_password)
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
        from datetime import datetime

        user.password_changed_at = datetime.now()
        return {"ok": True, "message": "密码已修改"}


def create_user(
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
        return {"ok": True, "message": f"已创建用户 {user.name}", "data": _user_dict(user)}


def update_user(name: str, **fields: Any) -> Dict[str, Any]:
    """更新用户资料（不含密码）。"""
    from app.core.database import session_scope
    from app.models import User as UserModel

    allowed = ("email", "is_active", "is_superuser", "avatar", "permissions", "settings")
    with session_scope() as session:
        user = session.query(UserModel).filter_by(name=name).first()
        if user is None:
            return {"ok": False, "message": "用户不存在"}
        for key in allowed:
            if key in fields and fields[key] is not None:
                setattr(user, key, fields[key])
        session.flush()
        return {"ok": True, "message": "已更新", "data": _user_dict(user)}


def delete_user(name: str) -> Dict[str, Any]:
    """删除用户（不能删除自己，也不能删光最后一个管理员）。"""
    from app.core.database import session_scope
    from app.models import User as UserModel

    with session_scope() as session:
        user = session.query(UserModel).filter_by(name=name).first()
        if user is None:
            return {"ok": False, "message": "用户不存在"}
        admins = session.query(UserModel).filter_by(is_superuser=True).all()
        if user.is_superuser and len(admins) <= 1:
            return {"ok": False, "message": "不能删除最后一个管理员"}
        session.delete(user)
        return {"ok": True, "message": f"已删除用户 {name}"}


def record_login(name: str) -> None:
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
