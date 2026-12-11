"""1688 货源匹配：只给三个库的商品做成本取数。

范围约定（用户明确要求）：**只采选品库 / 自选库 / 竞品库**，全站商品不进来。
通道约定：走 AmzPilot 内置浏览器（独立 1688 profile），不用 CDP；单账号串行、
每次抓取间隔不低于站点配置的 ``interval_seconds``（默认 8s）、有日配额、连续验证码熔断。

匹配策略（P1）：以图搜货为主。取 Amazon 主图 → 1688 图搜 → 解析前 20 条候选 → 落
``amz_supplier_offers``（状态 draft，带位次分）；人工在详情卡片点「用这个价」才写
``amz_product_costs`` 并置 confirmed。标题匹配只用于没有主图时的兜底。
"""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlparse

from sqlalchemy import func, select

from app.application.amz.internal_browser import chrome_executable
from app.application.amz.site import is_supplier_site, merged_settings, site_role
from app.db.models.amz import (
    AmzLibraryItem,
    AmzProduct,
    AmzProductCost,
    AmzSite,
    AmzSupplierOffer,
)
from app.runtime.config import settings
from app.runtime.log import logger

# 只有这三个库参与 1688 成本采集
COST_LIBRARY_KINDS = ("selection", "watchlist", "competitor")
LIBRARY_LABELS = {"selection": "选品库", "watchlist": "自选库", "competitor": "竞品库"}

PROFILE_DIR_NAME = "amz-1688-profile"
_IMAGE_SEARCH_URL = "https://s.1688.com/youyuan/index.htm?tab=imageSearch&imageAddress={image}"
_TEXT_SEARCH_URL = "https://s.1688.com/selloffer/offer_search.htm?keywords={keyword}"
_LOGIN_MARKERS = ("请登录", "登录后查看", "亲，请登录")
_CAPTCHA_MARKERS = ("滑动验证", "验证码", "punish", "baxia", "nocaptcha")

_LOCK = asyncio.Lock()
_playwright: Any = None
_context: Any = None
_consecutive_blocks = 0


class SupplierBlocked(RuntimeError):
    """1688 返回登录页或验证码，本商品放弃取数。"""


def _profile_dir() -> Path:
    path = Path(settings.CONFIG_PATH) / PROFILE_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


async def get_supplier_site(db: Any) -> Optional[AmzSite]:
    """取 1688 货源站点；没有就返回 None（由站点管理负责补建）。"""
    rows = (await db.execute(select(AmzSite).order_by(AmzSite.pri.desc()))).scalars().all()
    for site in rows:
        if is_supplier_site(site):
            return site
    return None


def _settings_of(site: AmzSite) -> dict[str, Any]:
    return merged_settings(site)


async def _open_context(site: AmzSite) -> Any:
    """懒启动 1688 专用持久化上下文（独立 profile，中文环境）。"""
    global _playwright, _context
    if _context is not None:
        return _context

    from playwright.async_api import async_playwright

    conf = _settings_of(site)
    kwargs: dict[str, Any] = {
        "user_data_dir": str(_profile_dir()),
        "headless": bool(conf.get("browser_headless", True)),
        "locale": "zh-CN",
        "timezone_id": "Asia/Shanghai",
        "viewport": {"width": 1440, "height": 960},
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-dev-shm-usage",
        ],
    }
    executable = chrome_executable()
    if executable:
        kwargs["executable_path"] = executable
    if site.ua:
        kwargs["user_agent"] = site.ua
    if site.proxy:
        proxies = settings.PROXY or {}
        proxy_url = proxies.get("https") or proxies.get("http")
        if proxy_url:
            kwargs["proxy"] = {"server": proxy_url}

    _playwright = await async_playwright().start()
    try:
        _context = await _playwright.chromium.launch_persistent_context(**kwargs)
    except Exception:
        with suppress(Exception):
            await _playwright.stop()
        _playwright = None
        raise
    _context.set_default_timeout(60000)
    logger.info("[amz-1688] 内置浏览器已启动（profile=%s）", _profile_dir())
    return _context


async def close_browser() -> None:
    """进程退出或配置切换时关闭 1688 上下文。"""
    global _playwright, _context
    context, playwright = _context, _playwright
    _context = None
    _playwright = None
    if context is not None:
        with suppress(Exception):
            await context.close()
    if playwright is not None:
        with suppress(Exception):
            await playwright.stop()


def _cookie_items(cookie: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for part in (cookie or "").split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if not name:
            continue
        items.append(
            {
                "name": name,
                "value": value.strip(),
                "domain": ".1688.com",
                "path": "/",
            }
        )
    return items


def _parse_price(text: str) -> Optional[float]:
    match = re.search(r"[¥￥]\s*([0-9]+(?:\.[0-9]+)?)", text or "")
    if not match:
        match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*元", text or "")
    if not match:
        return None
    with suppress(ValueError):
        return float(match.group(1))
    return None


def _parse_moq(text: str) -> Optional[int]:
    match = re.search(r"起订[量]?\s*[:：]?\s*([0-9]+)", text or "")
    if not match:
        match = re.search(r"([0-9]+)\s*(?:件|个|套|只)\s*起", text or "")
    if not match:
        return None
    with suppress(ValueError):
        return int(match.group(1))
    return None


def _offer_id(url: str) -> str:
    """从详情链接里取 1688 商品 id。"""
    match = re.search(r"detail\.1688\.com/offer/(\d+)", url or "")
    if match:
        return match.group(1)
    match = re.search(r"[?&]offerId=(\d+)", url or "")
    return match.group(1) if match else (url or "")[:64]


async def _extract_cards(page: Any, limit: int) -> list[dict[str, Any]]:
    """在结果页里抽取货源卡片。1688 前端结构会变，这里按链接锚点兜底。"""
    script = """
    (limit) => {
      const anchors = [...document.querySelectorAll('a[href*="detail.1688.com/offer"]')];
      const seen = new Set();
      const rows = [];
      for (const a of anchors) {
        const href = a.href || '';
        const id = (href.match(/offer\\/(\\d+)/) || [])[1] || href;
        if (!id || seen.has(id)) continue;
        seen.add(id);
        let box = a.closest('div[class*="offer"], div[class*="card"], li, div');
        for (let i = 0; i < 4 && box && box.innerText.length < 20; i += 1) {
          box = box.parentElement;
        }
        const text = (box ? box.innerText : a.innerText) || '';
        const img = (box && box.querySelector('img')) || a.querySelector('img');
        rows.push({
          href,
          text: text.replace(/\\s+/g, ' ').trim().slice(0, 400),
          image: img ? (img.src || img.getAttribute('data-src') || '') : '',
        });
        if (rows.length >= limit) break;
      }
      return rows;
    }
    """
    with suppress(Exception):
        rows = await page.evaluate(script, limit)
        if rows:
            return rows
    return []


async def _fetch_image_search(site: AmzSite, image_url: str, limit: int = 20) -> list[dict[str, Any]]:
    """用 1688 图搜拿候选货源。"""
    conf = _settings_of(site)
    wait_ms = int(conf.get("browser_wait_ms") or 3000)
    url = _IMAGE_SEARCH_URL.format(image=quote(image_url, safe=""))

    async with _LOCK:
        context = await _open_context(site)
        cookies = _cookie_items(site.cookie or "")
        if cookies:
            with suppress(Exception):
                await context.add_cookies(cookies)

        page = await context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            with suppress(Exception):
                await page.wait_for_load_state("load", timeout=20000)
            with suppress(Exception):
                await page.wait_for_selector('a[href*="detail.1688.com/offer"]', timeout=25000)
            await page.wait_for_timeout(max(0, wait_ms))
            html = await page.content()
            lowered = (html or "").lower()
            if any(marker in html for marker in _CAPTCHA_MARKERS) or "punish" in lowered:
                raise SupplierBlocked("1688 触发验证码/风控拦截")
            if any(marker in html for marker in _LOGIN_MARKERS) and 'detail.1688.com/offer' not in html:
                raise SupplierBlocked("1688 未登录或登录态失效")
            return await _extract_cards(page, limit)
        finally:
            with suppress(Exception):
                await page.close()


def _score_by_rank(index: int, total: int) -> float:
    """位次分：图搜排序越靠前，分数越高（40 分封顶）。"""
    if total <= 0:
        return 0.0
    return round(max(0.0, 40.0 * (1 - index / max(total, 10))), 1)


async def _daily_quota_used(db: Any, site_id: int) -> int:
    since = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    statement = select(func.count(func.distinct(AmzSupplierOffer.asin))).where(
        AmzSupplierOffer.site_id == site_id,
        AmzSupplierOffer.fetched_at >= since,
    )
    return int((await db.execute(statement)).scalar() or 0)


async def _product_image(db: Any, site_id: int, asin: str) -> tuple[str, str]:
    """取商品主图和标题：优先详情表，其次商品表。"""
    product = (
        await db.execute(
            select(AmzProduct).where(AmzProduct.site_id == site_id, AmzProduct.asin == asin)
        )
    ).scalars().first()
    image = (product.image_url if product else "") or ""
    title = (product.title if product else "") or ""
    if not image or not title:
        item = (
            await db.execute(
                select(AmzLibraryItem).where(
                    AmzLibraryItem.site_id == site_id,
                    AmzLibraryItem.asin == asin,
                    AmzLibraryItem.library_kind.in_(COST_LIBRARY_KINDS),
                )
            )
        ).scalars().first()
        if item is not None:
            image = image or item.image_url
            title = title or item.title
    return image, title


async def asin_in_cost_libraries(db: Any, site_id: int, asin: str) -> Optional[str]:
    """ASIN 是否在三库之一；返回库标识，不在则 None。"""
    row = (
        await db.execute(
            select(AmzLibraryItem.library_kind).where(
                AmzLibraryItem.site_id == site_id,
                AmzLibraryItem.asin == asin,
                AmzLibraryItem.library_kind.in_(COST_LIBRARY_KINDS),
            )
        )
    ).scalars().first()
    return row


async def match_asin(
    db: Any,
    *,
    site: AmzSite,
    asin: str,
    market_site_id: Optional[int] = None,
    force: bool = False,
) -> dict[str, Any]:
    """给单个 ASIN 跑一次 1688 取数，返回统计信息。

    ``site`` 是 1688 货源站点（提供 Cookie/间隔/配额），``market_site_id`` 是
    Amazon 市场站点 id，三库条目与成本记录都挂在这个站点上。
    """
    global _consecutive_blocks

    market_id = int(market_site_id or site.id)
    asin = (asin or "").strip().upper()
    kind = await asin_in_cost_libraries(db, market_id, asin)
    if not kind:
        raise PermissionError("该 ASIN 不在选品库/自选库/竞品库，1688 不采集全站商品")

    conf = _settings_of(site)
    blocked_until = str(conf.get("cost_blocked_until") or "")
    if blocked_until and not force:
        with suppress(ValueError):
            if datetime.fromisoformat(blocked_until) > datetime.now():
                raise RuntimeError(f"1688 熔断冷却中（{blocked_until[:16].replace('T', ' ')} 前不再取数）")
    if not force:
        used = await _daily_quota_used(db, market_id)
        quota = int(conf.get("daily_quota") or 200)
        if used >= quota:
            raise RuntimeError(f"1688 今日配额已用完（{used}/{quota}），明天再跑")

    image, title = await _product_image(db, market_id, asin)
    if not image:
        raise RuntimeError("商品没有主图，无法以图搜货；请先在详情里补图或改用标题搜索")

    interval = max(5.0, float(conf.get("interval_seconds") or 8))
    await asyncio.sleep(interval)

    try:
        cards = await _fetch_image_search(site, image)
        _consecutive_blocks = 0
        if _settings_of(site).get("cost_blocked_until"):
            merged = _settings_of(site)
            merged.pop("cost_blocked_until", None)
            site.settings = merged
    except SupplierBlocked as error:
        _consecutive_blocks += 1
        breaker = int(conf.get("captcha_breaker") or 3)
        site.last_error = str(error)
        if _consecutive_blocks >= breaker:
            site.last_test_ok = False
            site.last_error = f"{error}（连续 {_consecutive_blocks} 次，已熔断）"
            merged = _settings_of(site)
            merged["cost_blocked_until"] = (datetime.now() + timedelta(hours=6)).isoformat(timespec="seconds")
            site.settings = merged
            logger.warning("[amz-1688] 连续 %s 次风控，熔断 6 小时", _consecutive_blocks)
        await db.commit()
        raise

    now = datetime.now()
    saved = 0
    for index, card in enumerate(cards):
        url = card.get("href") or ""
        offer_id = _offer_id(url)
        if not offer_id:
            continue
        text = card.get("text") or ""
        existing = (
            await db.execute(
                select(AmzSupplierOffer).where(
                    AmzSupplierOffer.site_id == market_id,
                    AmzSupplierOffer.asin == asin,
                    AmzSupplierOffer.offer_id == offer_id,
                )
            )
        ).scalars().first()
        offer = existing or AmzSupplierOffer(
            site_id=market_id, asin=asin, offer_id=offer_id, source="1688"
        )
        offer.offer_url = url
        offer.offer_title = text[:400]
        offer.offer_image = card.get("image") or ""
        offer.price_cny = _parse_price(text)
        offer.moq = _parse_moq(text)
        offer.match_type = "image"
        offer.match_score = _score_by_rank(index, len(cards))
        offer.rank_no = index + 1
        offer.raw_json = json.dumps(card, ensure_ascii=False)[:4000]
        offer.fetched_at = now
        offer.updated_at = now
        if existing is None:
            db.add(offer)
        saved += 1

    cost = (
        await db.execute(
            select(AmzProductCost).where(
                AmzProductCost.site_id == market_id, AmzProductCost.asin == asin
            )
        )
    ).scalars().first()
    if cost is None:
        cost = AmzProductCost(site_id=market_id, asin=asin, status="draft")
        db.add(cost)
    cost.fetched_at = now
    cost.updated_at = now
    cost.match_type = "image"
    site.last_error = ""
    await db.commit()
    logger.info("[amz-1688] %s 取到 %s 条候选货源", asin, saved)
    return {"asin": asin, "offers": saved, "library": kind, "image": image, "title": title}


async def list_offers(db: Any, *, site_id: int, asin: str) -> list[AmzSupplierOffer]:
    statement = (
        select(AmzSupplierOffer)
        .where(AmzSupplierOffer.site_id == site_id, AmzSupplierOffer.asin == asin)
        .order_by(AmzSupplierOffer.match_score.desc(), AmzSupplierOffer.id.asc())
        .limit(30)
    )
    return list((await db.execute(statement)).scalars().all())


async def get_cost(db: Any, *, site_id: int, asin: str) -> Optional[AmzProductCost]:
    return (
        await db.execute(
            select(AmzProductCost).where(
                AmzProductCost.site_id == site_id, AmzProductCost.asin == asin
            )
        )
    ).scalars().first()


async def confirm_offer(
    db: Any,
    *,
    site_id: int,
    asin: str,
    offer_id: Optional[str] = None,
    cost_cny: Optional[float] = None,
    freight_cny: Optional[float] = None,
    exchange_rate: float = 7.2,
    updated_by: str = "",
) -> AmzProductCost:
    """人工确认成本：用候选报价或直接手填单价。"""
    asin = (asin or "").strip().upper()
    offer = None
    if offer_id:
        offer = (
            await db.execute(
                select(AmzSupplierOffer).where(
                    AmzSupplierOffer.site_id == site_id,
                    AmzSupplierOffer.asin == asin,
                    AmzSupplierOffer.offer_id == offer_id,
                )
            )
        ).scalars().first()
        if offer is None:
            raise ValueError("候选货源不存在")
        cost_cny = offer.price_cny if cost_cny is None else cost_cny
    if cost_cny is None:
        raise ValueError("缺少成本单价")

    cost = await get_cost(db, site_id=site_id, asin=asin)
    if cost is None:
        cost = AmzProductCost(site_id=site_id, asin=asin)
        db.add(cost)
    cost.offer_id = offer_id or cost.offer_id
    if offer is not None:
        cost.offer_url = offer.offer_url
        cost.offer_title = offer.offer_title
        cost.offer_image = offer.offer_image
        cost.match_type = offer.match_type
        offer.status = "confirmed"
    else:
        cost.match_type = "manual"
    cost.cost_cny = float(cost_cny)
    cost.freight_cny = freight_cny
    cost.exchange_rate = exchange_rate
    cost.cost_usd = round(float(cost_cny) / exchange_rate, 4) if exchange_rate else None
    if freight_cny is not None:
        cost.cost_usd = round((float(cost_cny) + float(freight_cny)) / exchange_rate, 4)
    cost.status = "confirmed"
    cost.updated_by = updated_by
    cost.updated_at = datetime.now()
    cost.fetched_at = cost.fetched_at or datetime.now()
    await db.commit()
    return cost


async def reject_offer(db: Any, *, site_id: int, asin: str, offer_id: str) -> bool:
    offer = (
        await db.execute(
            select(AmzSupplierOffer).where(
                AmzSupplierOffer.site_id == site_id,
                AmzSupplierOffer.asin == asin,
                AmzSupplierOffer.offer_id == offer_id,
            )
        )
    ).scalars().first()
    if offer is None:
        return False
    offer.status = "rejected"
    offer.updated_at = datetime.now()
    await db.commit()
    return True


async def cost_summary(db: Any, *, site_id: int) -> dict[str, Any]:
    """三库成本总览：库内数量、已取数、已确认、今日配额。"""
    counts: dict[str, int] = {}
    for kind in COST_LIBRARY_KINDS:
        counts[kind] = int(
            (
                await db.execute(
                    select(func.count(AmzLibraryItem.id)).where(
                        AmzLibraryItem.site_id == site_id,
                        AmzLibraryItem.library_kind == kind,
                    )
                )
            ).scalar()
            or 0
        )
    total = sum(counts.values())
    matched = int(
        (
            await db.execute(
                select(func.count(func.distinct(AmzSupplierOffer.asin))).where(
                    AmzSupplierOffer.site_id == site_id
                )
            )
        ).scalar()
        or 0
    )
    confirmed = int(
        (
            await db.execute(
                select(func.count(AmzProductCost.id)).where(
                    AmzProductCost.site_id == site_id, AmzProductCost.status == "confirmed"
                )
            )
        ).scalar()
        or 0
    )
    site = await get_supplier_site(db)
    used = await _daily_quota_used(db, site_id) if site else 0
    quota = int((_settings_of(site).get("daily_quota") if site else 200) or 200)
    return {
        "libraries": counts,
        "library_total": total,
        "matched": matched,
        "confirmed": confirmed,
        "quota_used": used,
        "quota": quota,
        "site_ready": site is not None,
        "site_name": site.name if site else "",
        "site_error": (site.last_error if site else "") or "",
        "has_cookie": bool(site and site.cookie),
    }


async def pending_asins(db: Any, *, site_id: int, limit: int = 20) -> list[str]:
    """三库里还没取过 1688 的 ASIN，供批量任务按顺序跑。"""
    have = select(AmzSupplierOffer.asin).where(AmzSupplierOffer.site_id == site_id)
    statement = (
        select(AmzLibraryItem.asin)
        .where(
            AmzLibraryItem.site_id == site_id,
            AmzLibraryItem.library_kind.in_(COST_LIBRARY_KINDS),
            AmzLibraryItem.asin.not_in(have),
        )
        .order_by(AmzLibraryItem.updated_at.desc())
        .limit(limit)
    )
    return list((await db.execute(statement)).scalars().all())


async def run_cost_match(limit: int = 20) -> dict[str, Any]:
    """定时任务入口：只跑三库里还没取过 1688 的商品。

    每天一次、默认 20 条，配合站点里的间隔/配额/熔断，尽量做到长期不封。
    """
    from app.application.amz.site import ensure_default_site
    from app.db.session import AsyncSessionFactory

    done: list[str] = []
    failed: list[str] = []
    async with AsyncSessionFactory() as db:
        site = await ensure_default_site(db)
        source = await get_supplier_site(db)
        if source is None:
            logger.warning("[amz-1688] 没有货源站点，跳过本轮成本取数")
            return {"queued": 0, "done": done, "failed": failed}
        asins = await pending_asins(db, site_id=site.id, limit=limit)
        for asin in asins:
            try:
                await match_asin(db, site=source, asin=asin, market_site_id=site.id)
                done.append(asin)
            except SupplierBlocked as error:
                logger.warning("[amz-1688] %s 风控中断，本轮提前结束：%s", asin, error)
                failed.append(asin)
                break
            except Exception as error:
                logger.warning("[amz-1688] %s 取数失败：%s", asin, error)
                failed.append(asin)
    return {"queued": len(asins), "done": done, "failed": failed}
