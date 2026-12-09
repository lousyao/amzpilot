"""API 路由装配。

按领域拆分端点模块（``endpoints/*.py``），此处集中登记前缀与标签并装配。
新增功能时：在对应领域模块里加端点，这里不用改。
"""

from __future__ import annotations

from typing import NamedTuple

from fastapi import APIRouter

from app.api.endpoints import (
    auth,
    backups,
    browser,
    categories,
    fba,
    logging,
    products,
    rankings,
    runtime,
    settings,
    sites,
    watchlist,
)


class RouterSpec(NamedTuple):
    """声明一个领域路由器及其公开路径元数据。"""

    router: APIRouter
    prefix: str
    tags: list


# 领域路由登记表：新增领域时在此追加一行即可
ROUTER_SPECS: list[RouterSpec] = [
    RouterSpec(auth.router, "", ["auth"]),
    RouterSpec(rankings.router, "", ["rankings"]),
    RouterSpec(categories.router, "", ["categories"]),
    RouterSpec(products.router, "", ["products"]),
    RouterSpec(fba.router, "", ["fba"]),
    RouterSpec(settings.router, "", ["settings"]),
    RouterSpec(backups.router, "", ["backups"]),
    RouterSpec(runtime.router, "", ["runtime"]),
    RouterSpec(watchlist.router, "", ["watchlist"]),
    RouterSpec(browser.router, "", ["browser"]),
    RouterSpec(sites.router, "", ["sites"]),
    RouterSpec(logging.router, "", ["logging"]),
]


def build_api_router() -> APIRouter:
    """装配带统一前缀的 API 路由。"""
    root = APIRouter(prefix="/api/v1")
    for spec in ROUTER_SPECS:
        root.include_router(spec.router, prefix=spec.prefix, tags=spec.tags)
    return root


api_router = build_api_router()
