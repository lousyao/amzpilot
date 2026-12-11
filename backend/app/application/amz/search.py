"""Amazon 搜索：本地采集库与 Amazon 美国站实时搜索。

本地库以 ``amz_products`` 为主，标题做模糊匹配，ASIN 做精确匹配。
实时搜索只在用户提交时请求 Amazon 搜索结果页，并复用站点 Cookie、UA、代理和
请求间隔；结果不写数据库，避免把一次搜索污染成采集记录。
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from typing import Any, Optional
from urllib.parse import quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import or_, select

from app.application.amz.collector import ASIN_RE, parse_price
from app.application.amz.site import proxy_url, request_headers
from app.db.models.amz import AmzProduct, AmzSite
from app.db.session import AsyncSessionFactory

_SEARCH_CACHE_TTL = timedelta(minutes=10)
_SEARCH_CACHE: dict[tuple[int, str], tuple[datetime, list[dict[str, Any]]]] = {}
_SEARCH_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}


def _product_to_item(product: AmzProduct) -> dict[str, Any]:
    """把本地商品收敛为搜索弹窗需要的统一字段。"""
    return {
        "source": "local",
        "asin": product.asin,
        "title": product.title or "",
        "image_url": product.image_url or "",
        "price": product.price,
        "rating": product.rating,
        "reviews": product.reviews,
        "rank": product.rank,
        "category": product.category_name or "",
        "url": product.product_url or f"https://www.amazon.com/dp/{product.asin}",
        "last_seen": product.last_seen.isoformat() if product.last_seen else None,
    }


async def search_local(
    keyword: str,
    site_id: Optional[int] = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """搜索本地采集库，ASIN 精确命中优先，其次按标题匹配。"""
    keyword = keyword.strip()
    if not keyword:
        return []
    asin = keyword.upper()
    clauses = [AmzProduct.title.ilike(f"%{keyword}%")]
    if ASIN_RE.match(asin):
        clauses.append(AmzProduct.asin == asin)
    where = [or_(*clauses)]
    if site_id:
        where.append(AmzProduct.site_id == site_id)
    async with AsyncSessionFactory() as db:
        rows = (
            await db.execute(
                select(AmzProduct)
                .where(*where)
                .order_by(
                    AmzProduct.asin == asin if ASIN_RE.match(asin) else AmzProduct.id.asc(),
                    AmzProduct.last_seen.desc(),
                )
                .limit(max(1, min(limit, 50)))
            )
        ).scalars().all()
    return [_product_to_item(row) for row in rows]


def _parse_search_results(html: str, base_url: str, limit: int) -> list[dict[str, Any]]:
    """解析 Amazon 搜索结果页；只取有 ASIN 和标题的结果卡片。"""
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select(
        "div.s-result-item[data-component-type='s-search-result'], "
        "div.s-result-item[data-asin], div[data-asin][data-component-type='s-search-result']"
    )
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for card in cards:
        asin = (card.get("data-asin") or "").strip().upper()
        if not ASIN_RE.match(asin) or asin in seen:
            continue

        title_el = (
            card.select_one("h2 a span")
            or card.select_one("h2 span")
            or card.select_one("span.a-size-medium.a-color-base.a-text-normal")
            or card.select_one("span.a-size-base-plus.a-color-base.a-text-normal")
        )
        title = title_el.get_text(" ", strip=True) if title_el else ""
        if not title:
            continue

        image = card.select_one("img.s-image") or card.select_one("img")
        image_url = ""
        if image is not None:
            image_url = image.get("src") or image.get("data-src") or ""

        link = card.select_one("a[href*='/dp/']")
        product_url = urljoin(base_url + "/", link.get("href")) if link is not None else ""
        product_url = product_url or f"{base_url}/dp/{asin}"

        rating = None
        rating_el = card.select_one(".a-icon-alt") or card.select_one("[aria-label*='out of 5']")
        if rating_el is not None:
            text = rating_el.get_text(" ", strip=True) or rating_el.get("aria-label") or ""
            match = re.search(r"([\d.]+)\s+out of 5", text)
            if match:
                rating = float(match.group(1))

        reviews = None
        review_link = card.select_one("a[href*='customerReviews']") or card.select_one(
            "a[href*='product-reviews']"
        )
        if review_link is not None:
            aria = review_link.get("aria-label") or ""
            match = re.search(r"([\d,]+)\s+ratings?", aria)
            if match:
                reviews = int(match.group(1).replace(",", ""))
            if reviews is None:
                review_text = re.sub(r"\D", "", review_link.get_text(" ", strip=True))
                reviews = int(review_text) if review_text else None

        seen.add(asin)
        items.append(
            {
                "source": "amazon",
                "asin": asin,
                "title": title,
                "image_url": image_url,
                "price": parse_price(card),
                "rating": rating,
                "reviews": reviews,
                "rank": len(items) + 1,
                "category": "",
                "url": product_url,
                "last_seen": None,
            }
        )
        if len(items) >= max(1, min(limit, 50)):
            break
    return items


async def search_amazon(
    site: AmzSite,
    keyword: str,
    limit: int = 20,
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """请求 Amazon 美国站搜索结果页；返回 (结果, 错误信息)。"""
    keyword = keyword.strip()
    if not keyword:
        return [], None
    key = (site.id, keyword.lower())
    cached = _SEARCH_CACHE.get(key)
    if cached and datetime.now() - cached[0] < _SEARCH_CACHE_TTL:
        return cached[1], None

    lock = _SEARCH_LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        cached = _SEARCH_CACHE.get(key)
        if cached and datetime.now() - cached[0] < _SEARCH_CACHE_TTL:
            return cached[1], None

        base_url = (site.base_url or "").rstrip("/")
        url = f"{base_url}/s?k={quote_plus(keyword)}&ref=nb_sb_noss"
        # 搜索是低频操作，但仍按站点请求间隔做一次限速，避免连续搜索触发风控。
        await asyncio.sleep(min(max(float(site.request_interval or 2.0), 1.0), 3.0))
        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=max(15, int(site.timeout or 30)),
                proxy=proxy_url(site),
            ) as client:
                response = await client.get(url, headers=request_headers(site))
        except httpx.HTTPError as error:
            return [], f"Amazon 搜索请求失败：{error}"
        if response.status_code != 200:
            return [], f"Amazon 搜索返回 HTTP {response.status_code}"
        text = response.text
        if "captcha" in text.lower() or "validatecaptcha" in text.lower():
            return [], "Amazon 返回验证码，请先在站点管理中更新 Cookie"
        items = _parse_search_results(text, base_url, limit)
        if not items:
            return [], "Amazon 未返回可解析的商品结果"
        _SEARCH_CACHE[key] = (datetime.now(), items)
        return items, None
