"""
Amazon 榜单推荐（仪表盘「推荐商品」）。

数据来源是亚马逊自己的榜单首页，不是本地库排序：
- ``/gp/bestsellers``：美国站 Best Sellers
- ``/gp/new-releases``：美国站 New Releases

同一站点 30 分钟内只抓一次，避免仪表盘反复刷新把 Amazon 打出风控；
抓取串行加锁，和后台采集共用站点 Cookie / UA / 代理。
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Optional

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select

from app.application.amz.collector import SiteConfig, parse_products
from app.application.amz.site import is_supplier_site, request_headers
from app.db.models.amz import AmzSite
from app.db.session import AsyncSessionFactory
from app.runtime.log import logger

BOARD_PATHS: dict[str, str] = {
    "bestsellers": "/gp/bestsellers",
    "new-releases": "/gp/new-releases",
}
BOARD_LABELS: dict[str, str] = {
    "bestsellers": "Best Sellers",
    "new-releases": "New Releases",
}
CACHE_TTL_SECONDS = 1800

_lock = asyncio.Lock()
_cache: dict[tuple[int, str], tuple[float, list[dict[str, Any]], str]] = {}


def board_label(board: str) -> str:
    """返回榜单的中文显示名。"""
    return "Best Sellers 热销榜" if board == "bestsellers" else "New Releases 新品榜"


_GROUP_HEAD_RE = re.compile(r"^(?:Best Sellers|New Releases|Amazon Best Sellers) in\s+", re.I)


def parse_board_groups(html: str) -> dict[str, str]:
    """把首页榜单的分区名映射到 ASIN，例如 Books / Automotive。"""
    soup = BeautifulSoup(html, "html.parser")
    groups: dict[str, str] = {}
    for block in soup.select(".p13n-sc-shoveler, div[id='gridItemRoot']"):
        heading = block.select_one("h2.a-carousel-heading, .zg-bdg-text")
        if heading is None:
            container = block.find_previous("h2", class_="a-carousel-heading")
            name = container.get_text(" ", strip=True) if container else ""
        else:
            name = heading.get_text(" ", strip=True)
        name = _GROUP_HEAD_RE.sub("", name).replace("&amp;", "&").strip()
        if not name or name.lower().endswith("see more"):
            continue
        for node in block.select("[data-asin]"):
            asin = (node.get("data-asin") or "").strip().upper()
            if asin and asin not in groups:
                groups[asin] = name
    return groups


async def _pick_site(db: Any, site_id: Optional[int]) -> AmzSite:
    """选定榜单来源站点：显式指定优先，否则用启用中的美国站。"""
    if site_id:
        site = await db.get(AmzSite, site_id)
        if site is None:
            raise ValueError("站点不存在")
        if is_supplier_site(site):
            raise ValueError("货源站点没有 Amazon 榜单")
        return site

    sites = (
        await db.execute(
            select(AmzSite)
            .where(AmzSite.is_active.is_(True))
            .order_by(AmzSite.pri, AmzSite.id)
        )
    ).scalars().all()
    candidates = [site for site in sites if not is_supplier_site(site)]
    for site in candidates:
        if (site.marketplace or "").upper() == "US":
            return site
    if not candidates:
        raise ValueError("没有可用的 Amazon 站点")
    return candidates[0]


async def _scrape(cfg: SiteConfig, board: str) -> tuple[list[dict[str, Any]], str]:
    """抓取一次榜单页并解析商品卡片。"""
    url = f"{cfg.base_url}{BOARD_PATHS[board]}"
    async with httpx.AsyncClient(
        headers=request_headers(cfg),
        timeout=cfg.timeout,
        follow_redirects=True,
        proxy=cfg.proxy,
    ) as client:
        response = await client.get(url)

    if response.status_code != 200:
        raise RuntimeError(f"榜单页返回 HTTP {response.status_code}")
    lowered = response.text.lower()
    if "captcha" in lowered or "enter the characters you see below" in lowered:
        raise RuntimeError("榜单页命中 Amazon 验证码")

    scraped = parse_products(response.text, cfg.base_url)
    groups = parse_board_groups(response.text)
    products = [
        {
            "asin": item.asin,
            "title": item.title,
            "image_url": item.image_url,
            "price": item.price,
            "rating": item.rating,
            "reviews": item.reviews,
            "rank": item.rank,
            "url": item.product_url.split("/ref=")[0],
            "category": groups.get(item.asin, board_label(board)),
        }
        for item in scraped
    ]
    return products, str(response.url)


async def fetch_board(
    board: str,
    site_id: Optional[int] = None,
    limit: int = 10,
) -> dict[str, Any]:
    """返回榜单商品；同站点同榜单 30 分钟内走缓存。"""
    if board not in BOARD_PATHS:
        raise ValueError("不支持的榜单类型")

    cache_key = (site_id or 0, board)
    hit = _cache.get(cache_key)
    now = time.time()
    if hit and now - hit[0] < CACHE_TTL_SECONDS:
        products, source_url = hit[1], hit[2]
        return {
            "board": board,
            "label": board_label(board),
            "source_url": source_url,
            "fetched_at": int(hit[0]),
            "cached": True,
            "products": products[:limit],
        }

    async with _lock:
        hit = _cache.get(cache_key)
        now = time.time()
        if hit and now - hit[0] < CACHE_TTL_SECONDS:
            products, source_url = hit[1], hit[2]
            return {
                "board": board,
                "label": board_label(board),
                "source_url": source_url,
                "fetched_at": int(hit[0]),
                "cached": True,
                "products": products[:limit],
            }

        async with AsyncSessionFactory() as db:
            site = await _pick_site(db, site_id)
        products, source_url = await _scrape(SiteConfig.from_model(site), board)
        if not products:
            raise RuntimeError("榜单页没有解析到商品")

        _cache[(site.id, board)] = (time.time(), products, source_url)
        if site_id:
            _cache[(0, board)] = (time.time(), products, source_url)
        logger.info(
            "Amazon 榜单抓取完成 board=%s site=%s products=%s",
            board,
            site.marketplace,
            len(products),
        )
        return {
            "board": board,
            "label": board_label(board),
            "source_url": source_url,
            "fetched_at": int(time.time()),
            "cached": False,
            "products": products[:limit],
        }
