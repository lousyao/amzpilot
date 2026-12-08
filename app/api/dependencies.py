"""认证依赖：令牌校验与登录态注入。

令牌支持两种携带方式（与成熟实践一致）：
- Cookie：``amzpilot_token``
- 请求头：``Authorization: Bearer <token>``

未登录时返回 401；前端据此跳登录页。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException, Request, status

from app.core.auth import decode_token

TOKEN_COOKIE = "amzpilot_token"
HEADER_NAME = "authorization"


def _extract_token(request: Request) -> Optional[str]:
    """从请求中提取令牌。"""
    token = request.cookies.get(TOKEN_COOKIE)
    if token:
        return token
    auth = request.headers.get(HEADER_NAME, "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def get_current_user(request: Request) -> Dict[str, Any]:
    """FastAPI 依赖：校验登录态，未登录抛 401。

    Returns:
        用户信息字典（含 name / is_superuser）。
    """
    token = _extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录"
        )
    payload = decode_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="登录已过期，请重新登录"
        )

    name = payload.get("sub", "")
    # 顺带确认账号仍然有效（被停用/删除后立即失效）
    from app.core.auth import get_user

    user = get_user(name)
    if user is None or not user.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="账号不可用，请重新登录"
        )
    return {
        "name": name,
        "is_superuser": bool(user.get("is_superuser")),
        "exp": payload.get("exp"),
    }


def get_current_superuser(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """FastAPI 依赖：要求超级管理员。"""
    if not user.get("is_superuser"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限"
        )
    return user


def get_optional_user(request: Request) -> Optional[Dict[str, Any]]:
    """FastAPI 依赖：可选登录态（未登录返回 None，不抛错）。"""
    token = _extract_token(request)
    if not token:
        return None
    return decode_token(token)
