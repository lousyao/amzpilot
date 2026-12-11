"""Amazon 商品搜索接口。

一个搜索框同时面向本地采集库和 Amazon 美国站：
- ``source=local``：只查本地库，立即返回；
- ``source=amazon``：只查美国站实时结果；
- ``source=all``：并行查询，本地结果即使 Amazon 失败也会正常返回。
"""

from __future__ import annotations

import re
from typing import Any, Literal, Optional

from fastapi import Depends, Query
from sqlalchemy import select

from app.api.dependencies.auth import get_current_active_user_async
from app.api.response import ResponseAPIRouter
from app.application.amz.search import search_amazon, search_local
from app.application.amz.site import ensure_default_site
from app.db.models.amz import AmzSite
from app.db.session import AsyncSessionFactory

router = ResponseAPIRouter()


async def _search_site(site_id: Optional[int]) -> Optional[AmzSite]:
    """读取指定站点；未指定时优先取启用的美国站。"""
    async with AsyncSessionFactory() as db:
        if site_id:
            return await db.get(AmzSite, site_id)
        site = (
            await db.execute(
                select(AmzSite)
                .where(AmzSite.marketplace == "US", AmzSite.is_active.is_(True))
                .order_by(AmzSite.pri.asc(), AmzSite.id.asc())
            )
        ).scalars().first()
        if site:
            return site
        return await ensure_default_site(db)


@router.get("/search", summary="搜索本地采集库与 Amazon 美国站")
async def search(
    q: str = Query(..., min_length=1, max_length=120, description="商品标题或 ASIN"),
    source: Literal["local", "amazon", "all"] = Query(default="all"),
    site_id: Optional[int] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    _: Any = Depends(get_current_active_user_async),
) -> dict[str, Any]:
    """按来源返回商品搜索结果，统一使用 ASIN 作为商品身份。"""
    keyword = q.strip()
    local_result: dict[str, Any] = {"items": [], "total": 0, "error": None}
    amazon_result: dict[str, Any] = {"items": [], "total": 0, "error": None}
    asin_lookup = bool(re.fullmatch(r"[A-Z0-9]{10}", keyword.upper()))

    if source in {"local", "all"}:
        items = await search_local(keyword, site_id=site_id, limit=limit)
        local_result = {"items": items, "total": len(items), "error": None}

    if source in {"amazon", "all"}:
        # ASIN 搜索优先本地：本地已有该商品时不再请求 Amazon，避免无谓请求和风控。
        if source == "all" and asin_lookup and local_result["total"] > 0:
            amazon_result["skipped"] = True
        else:
            site = await _search_site(site_id)
            if site is None:
                amazon_result["error"] = "没有可用的 Amazon 美国站，请先创建站点"
            else:
                items, error = await search_amazon(site, keyword, limit=limit)
                amazon_result = {"items": items, "total": len(items), "error": error}

    return {
        "query": keyword,
        "source": source,
        "asin_local_first": asin_lookup,
        "local": local_result,
        "amazon": amazon_result,
    }
