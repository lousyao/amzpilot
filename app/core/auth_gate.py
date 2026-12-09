"""页面鉴权中间件。

职责边界：
- **页面路由**（``/``、``/login``）未登录 → 重定向到登录页
- **API 路由**未登录 → 保持 401 JSON（前端据此跳转，不做重定向）
- 静态资源（CSS/JS/图标）始终放行，否则登录页无法渲染
"""

from __future__ import annotations

import logging

from fastapi import Request
from fastapi.responses import RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.dependencies import TOKEN_COOKIE
from app.core.auth import decode_token

logger = logging.getLogger("amzpilot")

# 免登录路径前缀
#
# 🔴 status / shutdown 必须放行：
#    exe 面板（本地控制台）用它查服务状态、停服务，它没有浏览器里的登录 cookie。
#    这两个端点只监听 127.0.0.1，是本地控制面接口，不放行会导致
#    面板永远显示「未连接」、点「停止服务」也失败。
PUBLIC_PREFIXES = (
    "/login",
    "/api/v1/auth/login",
    "/api/v1/auth/setup",
    "/api/health",
    "/api/v1/status",
    "/api/v1/shutdown",
    "/static",
    "/favicon.ico",
)


class AuthGateMiddleware(BaseHTTPMiddleware):
    """页面级登录校验。"""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # 免登录路径
        if path.startswith(PUBLIC_PREFIXES):
            return await call_next(request)

        token = request.cookies.get(TOKEN_COOKIE)
        if not token:
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
        if not token:
            # 🔴 EventSource（浏览器原生 SSE 客户端）不能自定义请求头，
            #    只能把令牌放在 URL 查询参数上。
            token = request.query_params.get("token")
        if isinstance(token, str):
            token = token.strip() or None

        # 静态资源始终放行（登录页也要用到 CSS/JS）
        if path.startswith("/static") or path == "/favicon.ico":
            return await call_next(request)

        # API：未登录返回 401 JSON（前端据此跳转，不做重定向）
        if path.startswith("/api/"):
            if not token or not decode_token(token):
                from fastapi.responses import JSONResponse

                from app.api.response import fail

                return JSONResponse(
                    status_code=401,
                    content=fail("未登录或登录已过期", 401),
                )
            return await call_next(request)

        # 页面：未登录跳登录页
        if not token or not decode_token(token):
            return RedirectResponse(url="/login", status_code=302)

        return await call_next(request)
