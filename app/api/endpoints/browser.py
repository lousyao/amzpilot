"""内置浏览器 API 端点。

前端 iframe 加载 ``/api/v1/browser/view``，由后端渲染并改写后的页面。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Response

from app.api.response import Response as ApiResponse, ResponseAPIRouter
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from app.services.browser import PROXY_PREFIX, browser_service

router = ResponseAPIRouter()


class NavigateRequest(BaseModel):
    """导航请求。"""

    url: str = Field(..., description="目标 URL")
    wait: int = Field(0, description="额外等待秒数（0=用配置默认值）")


@router.post("/browser/navigate")
def navigate(payload: NavigateRequest) -> ApiResponse:
    """打开页面并返回页面信息（不含 HTML，前端通过 /browser/view 取）。

    🔴 人机验证检测：亚马逊把风控挑战页重定向到 /checkpoint/continue。
       这里明确标记出来，前端据此提示用户「请在此页手动完成验证」——
       浏览商品用的是独立浏览器实例，人工过完验证后 cookie 落盘，
       后续的采集入库就能直接继续。
    """
    state = browser_service.navigate(payload.url, wait=payload.wait)
    if state.error:
        # 🔴 失败走 HTTPException：状态码正确，且由统一异常处理器转成 Response 结构
        raise HTTPException(status_code=400, detail=state.error)
    data = state.to_dict()
    if "/checkpoint/" in (state.final_url or "") or "captcha" in (
        state.final_url or ""
    ).lower():
        data["captcha"] = True
        return ApiResponse(success=True, message="亚马逊要求人机验证，请在本页完成验证（验证后页面会自动刷新）", data=data)
    return ApiResponse(success=True, message="已加载", data=data)
@router.get("/browser/state")
def get_state() -> Dict[str, Any]:
    """当前页面状态。"""
    return browser_service.state().to_dict()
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
        }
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


@router.post("/browser/collect")
def collect_current_page(payload: NavigateRequest) -> Dict[str, Any]:
    """采集当前浏览页面的商品数据入库。

    🔴 这是「浏览商品」与「后台采集」之间的桥梁（2026-12-08）：
       两个浏览器实例不共享 cookie，改为通过数据库互通 ——
       用户浏览时顺手把该商品的价格/库存/评分等实时数据收进库，
       榜单页展示的销量等历史指标再从库里算出来。

    详情页 → 抽商品详情；榜单页 → 抽榜单条目。
    """
    from app.services.browser_collect import collect_from_browser

    state = browser_service.state()
    url = state.final_url or payload.url
    if not url:
        raise HTTPException(status_code=400, detail="尚未打开任何页面")
    # 🔴 renavigate=False：复用【当前已打开的页面】抽取，
    #    不再重复请求亚马逊（用户刚浏览完就点采集的场景）。
    result = collect_from_browser(url, wait=payload.wait, renavigate=False)
    return {
        "success": bool(result.get("ok")),
        "message": result.get("message", ""),
        "data": result,
    }


@router.post("/browser/sync-login")
def sync_login_state() -> Dict[str, Any]:
    """把浏览商品实例的登录态同步到采集实例。

    🔴 两个浏览器实例刻意不共享 profile（人工浏览不干扰无人值守采集），
       但亚马逊的人机验证是账号/IP 级的 —— 用户在浏览页手动过了验证后，
       可以显式把登录态同步给采集实例，避免采集反复撞墙。
    """
    from app.services.browser_collect import sync_login_state

    result = sync_login_state()
    return {
        "success": bool(result.get("ok")),
        "message": result.get("message", ""),
        "data": result,
    }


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
        return {"id": cat_id, "existed": True}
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
            "id": cat_id,
            "name": hint.get("category_name", ""),
            "path": hint["path"],
            "existed": False,
        }
def session_scope_ctx():
    """延迟导入会话上下文（避免模块级循环导入）。"""
    from app.core.database import session_scope

    return session_scope()
