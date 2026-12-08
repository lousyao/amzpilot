"""反向代理层：把前端静态资源与 API 分端口提供。

- **3555 反代端口**：用户浏览器访问的入口
- **3556 API 端口**：FastAPI 后端，只接受来自反代的请求

为什么用 Python 内置实现而不是便携 nginx：
- 少一个外部依赖，单 exe 分发即可运行（nginx 需要额外目录与进程管理）
- MP 的反代规则本质上就是「路径分层 + 缓存头 + 代理头透传」，用 ASGI 中间件
  实现更可控，也省掉 nginx 进程崩溃导致 502 的排查成本

保留 MP 的关键规则：
- SPA 回退：``try_files $uri $uri/ /index.html`` → 未知路径回 index.html
- API 透传：``/api`` 前缀转发到后端，透传 X-Real-IP / X-Forwarded-For
- 静态资源缓存分层：js/css 30 天、assets 1 年、service-worker 不缓存
- SSE 长连接：不缓冲，立即转发
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Callable, Iterable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("amz_scout")

# 端口约定：反代端口 = 用户访问入口，API 端口 = 后端
DEFAULT_PROXY_PORT = 3555
DEFAULT_API_PORT = 3556

# 静态资源缓存策略（照抄 MP nginx.common.conf）
JS_CSS_MAX_AGE = 30 * 24 * 3600      # 30 天
ASSET_MAX_AGE = 365 * 24 * 3600      # 1 年
INDEX_CACHE_CONTROL = "no-cache, no-store, must-revalidate"

# 由后端渲染的页面路由（不走静态回退）
BACKEND_PAGES = ("/login",)


class ProxyHeadersMiddleware(BaseHTTPMiddleware):
    """给反代进来的请求补齐来源信息。

    对应 nginx 的：
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    """

    async def dispatch(self, request: Request, call_next):
        client_host = request.client.host if request.client else "127.0.0.1"
        forwarded = request.headers.get("x-forwarded-for", "")
        request.state.client_ip = (
            forwarded.split(",")[0].strip() if forwarded else client_host
        )
        request.state.forwarded_for = (
            f"{forwarded}, {client_host}" if forwarded else client_host
        )
        return await call_next(request)


def _guess_mime(path: Path) -> str:
    """按扩展名推断 MIME 类型。"""
    suffix = path.suffix.lower()
    mapping = {
        ".html": "text/html; charset=utf-8",
        ".js": "application/javascript",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".ico": "image/x-icon",
        ".webp": "image/webp",
        ".woff": "font/woff",
        ".woff2": "font/woff2",
        ".txt": "text/plain; charset=utf-8",
        ".webmanifest": "application/manifest+json",
    }
    return mapping.get(suffix, "application/octet-stream")


def make_static_handler(web_dir: Path) -> Callable[[Request], Response]:
    """构造静态资源处理器（实现 MP 的 nginx 静态规则）。

    Args:
        web_dir: 前端资源根目录。

    Returns:
        处理请求的函数。
    """

    def handler(request: Request) -> Response:
        rel = request.url.path.lstrip("/") or "index.html"
        target = (web_dir / rel).resolve()

        # 防目录穿越
        try:
            target.relative_to(web_dir.resolve())
        except ValueError:
            return JSONResponse({"success": False, "message": "非法路径"}, status_code=400)

        if target.is_dir():
            target = target / "index.html"

        if not target.exists():
            # SPA 回退：未知路径返回 index.html（对应 try_files ... /index.html）
            index = web_dir / "index.html"
            if index.exists():
                return FileResponse(
                    index,
                    headers={"Cache-Control": INDEX_CACHE_CONTROL},
                )
            return JSONResponse(
                {"success": False, "message": "资源不存在"}, status_code=404
            )

        headers = {"Cache-Control": "public, max-age=31536000, immutable"}
        name = target.name

        if name == "index.html":
            headers = {"Cache-Control": INDEX_CACHE_CONTROL}
        elif name == "service-worker.js":
            # service-worker 不能长缓存，否则前端更新后浏览器仍注册旧版本
            headers = {"Cache-Control": "no-cache, must-revalidate"}
        elif target.suffix.lower() in (".js", ".css"):
            headers = {
                "Cache-Control": f"public, max-age={JS_CSS_MAX_AGE}",
                "Vary": "Accept-Encoding",
            }
        elif target.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg"):
            headers = {"Cache-Control": "public, max-age=31536000, immutable"}

        return FileResponse(
            target,
            media_type=_guess_mime(target),
            headers=headers,
        )

    return handler


def create_proxy_app(
    web_dir: Path,
    api_host: str = "127.0.0.1",
    api_port: int = DEFAULT_API_PORT,
) -> FastAPI:
    """创建反代应用。

    Args:
        web_dir: 前端资源目录。
        api_host: 后端地址。
        api_port: 后端端口。

    Returns:
        FastAPI 应用实例（监听在反代端口）。
    """
    import httpx
    from fastapi.responses import StreamingResponse

    proxy = httpx.AsyncClient(
        base_url=f"http://{api_host}:{api_port}",
        timeout=httpx.Timeout(600.0, connect=10.0),
        follow_redirects=False,
    )

    app = FastAPI(
        title="AMZ 选品库 反代",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(ProxyHeadersMiddleware)

    static_handler = make_static_handler(web_dir)

    @app.api_route(
        "/{full_path:path}",
        methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    )
    async def proxy_request(request: Request, full_path: str):
        """把请求按路径分层转发：/api → 后端，其余 → 前端静态资源。"""
        path = request.url.path

        # ---- API 与后端页面路由 → 转发后端 ----
        # 🔴 /login 必须转发后端，不能走静态回退 ——
        #    否则反代会把任意未知路径都回退成 index.html，
        #    登录页拿不到（浏览器会拿到主界面而不是登录表单）。
        if path.startswith("/api") or path in BACKEND_PAGES:
            body = await request.body()
            headers = {
                k: v
                for k, v in request.headers.items()
                if k.lower() not in ("host", "content-length", "connection")
            }
            headers["x-real-ip"] = getattr(request.state, "client_ip", "127.0.0.1")
            headers["x-forwarded-for"] = getattr(
                request.state, "forwarded_for", ""
            )
            headers["x-forwarded-proto"] = request.url.scheme

            upstream = await proxy.request(
                request.method,
                path,
                params=request.query_params,
                headers=headers,
                content=body if body else None,
            )

            resp_headers = {
                k: v
                for k, v in upstream.headers.items()
                if k.lower()
                not in ("content-encoding", "content-length", "transfer-encoding",
                        "connection", "keep-alive")
            }
            # SSE 事件流必须不缓冲（对应 nginx 的 proxy_buffering off）
            if "text/event-stream" in upstream.headers.get("content-type", ""):
                resp_headers["X-Accel-Buffering"] = "no"
                resp_headers["Cache-Control"] = "no-cache, no-transform"

            if request.method == "HEAD":
                return Response(status_code=upstream.status_code, headers=resp_headers)

            return Response(
                content=upstream.content,
                status_code=upstream.status_code,
                headers=resp_headers,
            )

        # ---- 前端静态资源 ----
        response = static_handler(request)
        if request.method == "HEAD":
            return Response(
                status_code=response.status_code,
                headers=dict(response.headers),
            )
        return response

    @app.on_event("shutdown")
    async def _close() -> None:
        await proxy.aclose()

    return app


def serve_proxy(
    web_dir: Path,
    proxy_port: int = DEFAULT_PROXY_PORT,
    api_port: int = DEFAULT_API_PORT,
    host: str = "127.0.0.1",
) -> None:
    """启动反代服务（阻塞）。"""
    import uvicorn

    app = create_proxy_app(web_dir, api_host=host, api_port=api_port)
    logger.info("[proxy] 反代监听 %s:%d → 后端 %s:%d",
                host, proxy_port, host, api_port)
    uvicorn.run(app, host=host, port=proxy_port, log_level="warning")
