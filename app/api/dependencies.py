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
    """从请求中提取令牌。

    来源优先级：Cookie → Authorization 头 → ``?token=`` 查询参数。

    🔴 查询参数这一路是给 EventSource 用的 —— 浏览器原生 SSE 客户端
       不能自定义请求头，只能把令牌放在 URL 上。
    """
    token = request.cookies.get(TOKEN_COOKIE)
    if token:
        return token.strip() or None
    auth = request.headers.get(HEADER_NAME, "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    # EventSource 只能通过 URL 传令牌
    query_token = request.query_params.get("token")
    if query_token:
        return query_token.strip() or None
    return None


def get_current_user(request: Request) -> Dict[str, Any]:
    """FastAPI 依赖：校验登录态，未登录抛 401。

    🔴 EventSource（浏览器原生 SSE 客户端）**无法自定义请求头**，
       只能通过 URL 查询参数携带凭据。因此这里额外接受 ``?token=``，
       供「运行日志」等 SSE 场景使用（与成熟实现的做法一致）。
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
