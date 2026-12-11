"""
可选：由后端直接托管前端（发行版单端口模式）。

开发环境是 node 的 ``public/server.js`` 托管 dist + 反代 /api；
发行版不能再要求用户装 Node，所以由后端自己把 dist 挂到根路径，
并把未命中的路径回退到 index.html（SPA）。

只有找到前端目录才挂载，找不到时行为与之前完全一致（纯 API 服务）。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles


def resolve_frontend_dir() -> Optional[Path]:
    """按优先级找前端 dist 目录：环境变量 → 包内 frontend → 仓库 frontend/dist。"""
    candidates: list[Path] = []
    env = (os.environ.get("AMZ_FRONTEND_DIST") or "").strip()
    if env:
        candidates.append(Path(env))

    here = Path(__file__).resolve().parent            # backend/app
    backend_dir = here.parent                          # backend
    candidates.extend(
        [
            backend_dir / "frontend",                  # 发行版：runtime/backend/frontend
            backend_dir / "frontend-dist",
            backend_dir.parent / "frontend" / "dist",  # 仓库结构
        ]
    )

    for path in candidates:
        try:
            if (path / "index.html").is_file():
                return path
        except OSError:
            continue
    return None


def install_frontend(app: FastAPI) -> None:
    """把前端 dist 挂到根路径；必须在所有 API 路由注册之后调用。"""
    dist = resolve_frontend_dir()
    if dist is None:
        return

    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="amz-assets")

    index_file = dist / "index.html"

    @app.get("/", include_in_schema=False)
    async def _amz_index() -> FileResponse:  # noqa: D401
        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})

    @app.get("/{full_path:path}", include_in_schema=False)
    async def _amz_spa(full_path: str) -> Response:
        # 形如 api/... 的请求走到这里说明没有对应端点，保持 404 语义
        if full_path.startswith(("api/", "health/")):
            return Response(status_code=404)
        # service worker 脚本不存在时必须真 404，绝不能把 index.html 当成 JS 返回：
        # 浏览器会把 HTML 当 SW 解析失败，旧 SW 反而永久残留，表现为“界面回滚到旧版”。
        if full_path.split("?")[0] in {"service-worker.js", "sw.js", "dev-sw.js"}:
            return Response(status_code=404, headers={"Cache-Control": "no-store"})
        candidate = (dist / full_path).resolve()
        try:
            candidate.relative_to(dist.resolve())
        except ValueError:
            return Response(status_code=404)
        if candidate.is_file():
            return FileResponse(candidate)
        # SPA 回退
        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})
