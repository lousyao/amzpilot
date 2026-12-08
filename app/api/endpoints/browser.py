"""内置浏览器 API 端点。

前端 iframe 加载 ``/api/v1/browser/view``，由后端渲染并改写后的页面。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from app.services.browser import PROXY_PREFIX, browser_service

router = APIRouter()


class NavigateRequest(BaseModel):
    """导航请求。"""

    url: str = Field(..., description="目标 URL")
    wait: int = Field(0, description="额外等待秒数（0=用配置默认值）")


@router.post("/browser/navigate")
def navigate(payload: NavigateRequest) -> Dict[str, Any]:
    """打开页面并返回页面信息（不含 HTML，前端通过 /browser/view 取）。"""
    state = browser_service.navigate(payload.url, wait=payload.wait)
    if state.error:
        return {"success": False, "message": state.error, "data": state.to_dict()}
    return {"success": True, "message": "已加载", "data": state.to_dict()}


@router.get("/browser/state")
def get_state() -> Dict[str, Any]:
    """当前页面状态。"""
    return {"success": True, "data": browser_service.state().to_dict()}


@router.get("/browser/view", response_class=HTMLResponse)
def view() -> HTMLResponse:
    """渲染当前页面（改写后的 HTML），供前端 iframe 加载。"""
    state = browser_service.state()
    if not state.html:
        return HTMLResponse(
            "<!doctype html><html><body style='font-family:sans-serif;padding:40px;"
            "color:#888;background:#1a1f27;color-scheme:dark'>"
            "<h3>浏览器尚未加载页面</h3>"
            "<p>在地址栏输入亚马逊网址后回车即可开始浏览。</p>"
            "</body></html>"
        )
    # 由我们自己控制响应头，绕开亚马逊的 X-Frame-Options
    return HTMLResponse(
        content=state.html,
        headers={
            "X-Frame-Options": "SAMEORIGIN",
            "Content-Security-Policy": (
                "frame-ancestors 'self'; "
                "img-src 'self' data: blob: https:; "
                "script-src 'self' 'unsafe-inline' 'unsafe-eval' https:; "
                "style-src 'self' 'unsafe-inline' https:; "
                "font-src 'self' data: https:; "
                "connect-src 'self' https:; "
                "media-src 'self' data: blob: https:"
            ),
            "Cache-Control": "no-store",
        },
    )


@router.get("/browser/proxy")
def proxy_resource(u: str = Query(..., description="原始资源 URL")) -> Response:
    """代理亚马逊静态资源（图片/脚本/样式）。"""
    try:
        content, ctype = browser_service.fetch_resource(u)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type=ctype,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.post("/browser/category")
def add_category_from_browser(payload: NavigateRequest) -> Dict[str, Any]:
    """把当前浏览的榜单页加入采集类目。

    流程：读当前页面的 URL/标题 → 解析出 New Releases 路径与类目名 →
    写入类目配置（已存在则跳过）。
    """
    from app.core.config import config
    from app.services import scout

    state = browser_service.state()
    url = state.final_url or payload.url
    hint = browser_service._extract_category_hint(url, state.title)
    if not hint.get("path"):
        raise HTTPException(
            status_code=400,
            detail="当前页面不是 New Releases 榜单页，无法添加类目",
        )

    cats = config.get("categories", default=[]) or []
    cat_id = f"{hint.get('slug', 'amazon')}-{hint.get('node_id', '')}".strip("-")
    if any(c.get("id") == cat_id for c in cats):
        return {
            "success": True,
            "message": f"类目「{hint.get('category_name') or cat_id}」已在采集列表中",
            "data": {"id": cat_id, "existed": True},
        }

    cats.append(
        {
            "id": cat_id,
            "name": hint.get("category_name", ""),
            "path": hint["path"],
            "url": f"https://www.amazon.com/gp/new-releases/{hint['path']}",
            "enabled": True,
        }
    )
    config.replace_section("categories", cats)

    with session_scope_ctx() as session:
        scout.sync_categories(session)

    return {
        "success": True,
        "message": f"已添加类目：{hint.get('category_name') or cat_id}",
        "data": {
            "id": cat_id,
            "name": hint.get("category_name", ""),
            "path": hint["path"],
            "existed": False,
        },
    }


def session_scope_ctx():
    """延迟导入会话上下文（避免模块级循环导入）。"""
    from app.core.database import session_scope

    return session_scope()
