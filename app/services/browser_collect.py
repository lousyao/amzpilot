"""浏览商品的采集入库服务。

🔴 这是「浏览商品」与「后台采集」之间的桥梁（2026-12-08 用户明确要求）：
   两个浏览器实例不共享 cookie，改为通过【数据库】互通：

   - 用户在「浏览商品」页看某个商品 → 本模块把详情页的实时数据抽出来入库；
   - 后台榜单采集也写同一张表 → 两边合成同一条单品历史序列；
   - 榜单页展示的销量/趋势等历史指标 ← 从这条序列算出来，而不是现抓现用。

入库分两层：
- ``products``：该 ASIN 的最新状态（列表页直接读，不用扫历史）；
- ``snapshots``：每次采集一条快照（算趋势、画走势的原料）。

库存（stock）等实时字段会覆盖到主表，同时进快照 —— 这是"入库后用于后期统计用"的落点。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product, Snapshot

logger = logging.getLogger("amzpilot")


def persist_product_detail(
    session: Session,
    data: Dict[str, Any],
    source: str = "browser",
    run_id: Optional[int] = None,
) -> bool:
    """把一次详情页采集结果写入数据库。

    Args:
        session: 数据库会话。
        data: :func:`app.collectors.product_detail.parse_product_payload` 的结果。
        source: 数据来源（browser / manual）。
        run_id: 关联的运行记录 ID（浏览采集通常为 None）。

    Returns:
        是否成功入库。
    """
    asin = (data.get("asin") or "").strip().upper()
    if not asin:
        return False

    product = session.execute(
        select(Product).where(Product.asin == asin)
    ).scalar_one_or_none()
    if product is None:
        product = Product(asin=asin, status="new")
        session.add(product)

    now = datetime.now()

    # ---- 主表：覆盖「实时」字段 ----
    # 🔴 只覆盖有新值的字段 —— 浏览页拿不到销量/插件字段时，
    #    不能把榜单采集到的数据清空。
    def _set(attr: str, value: Any) -> None:
        if value not in (None, "", []):
            setattr(product, attr, value)

    _set("title", data.get("title"))
    _set("brand", data.get("brand"))
    _set("image_url", data.get("image_url"))
    _set("product_url", data.get("product_url"))
    # 🔴 价格异常保护：浏览/插件采集偶尔会把套餐价、变体价抓成主价
    #    （如 $79.99 的商品抓成 $533.4）。主表是「最新可信值」，
    #    偏离历史价 3 倍以上时不覆盖，避免把展示价带偏；快照仍记录原始值。
    new_price = data.get("price")
    if new_price is not None and product.price:
        ratio = float(new_price) / float(product.price) if product.price else 1
        if ratio > 3 or ratio < 1 / 3:
            logger.warning(
                "[collect] %s 价格异常 %.2f（历史 %.2f），本次不覆盖主表",
                asin,
                float(new_price),
                float(product.price),
            )
            new_price = None
    _set("price", new_price)
    _set("list_price", data.get("list_price"))
    _set("rating", data.get("rating"))
    _set("reviews", data.get("reviews"))
    _set("availability", data.get("availability"))
    _set("stock", data.get("stock"))
    _set("seller", data.get("seller"))
    _set("merchant", data.get("merchant"))
    _set("bsr", data.get("bsr"))
    _set("bsr_root", data.get("bsr_root"))
    _set("bsr_root_name", data.get("bsr_root_name"))
    _set("bsr_sub", data.get("bsr_sub"))
    _set("bsr_sub_name", data.get("bsr_sub_name"))
    _set("variants", data.get("variants"))
    _set("listed_days", data.get("listed_days"))
    _set("street_date", data.get("street_date"))
    _set("date_first_available", data.get("date_first_available"))
    _set("sales_30d", data.get("sales_30d"))
    _set("revenue_30d", data.get("revenue_30d"))
    _set("fba_fee", data.get("fba_fee"))
    # 包装尺寸 / 重量：FBA 按包装尺寸计费，是后面算成本的基础数据
    _set("package_length_in", data.get("package_length_in"))
    _set("package_width_in", data.get("package_width_in"))
    _set("package_height_in", data.get("package_height_in"))
    _set("package_weight_lb", data.get("package_weight_lb"))

    if data.get("features"):
        product.features_json = json.dumps(
            data["features"], ensure_ascii=False
        )
    if data.get("detail_rows"):
        product.detail_json = json.dumps(
            data["detail_rows"], ensure_ascii=False
        )

    product.browsed_at = now
    product.last_seen = now
    # 浏览到的商品还没进过榜单时，给个默认类目名，避免列表页空白
    if not product.category_name:
        product.category_name = "浏览采集"

    session.flush()

    # ---- 快照：进历史序列 ----
    # 🔴 浏览采集没有 run_id，用 (asin, source, captured_at) 近似去重：
    #    同一分钟内重复浏览同一商品不重复记快照（避免刷数据）。
    recent = session.execute(
        select(Snapshot)
        .where(
            Snapshot.asin == asin,
            Snapshot.source == source,
            Snapshot.run_id.is_(None),
        )
        .order_by(Snapshot.captured_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if recent is not None:
        gap = (now - recent.captured_at).total_seconds()
        if gap < 60:
            return True

    session.add(
        Snapshot(
            asin=asin,
            product_id=product.id,
            run_id=run_id,
            source=source,
            rank=product.rank,
            bsr_root=product.bsr_root,
            bsr_root_name=product.bsr_root_name,
            bsr_sub=product.bsr_sub,
            bsr_sub_name=product.bsr_sub_name,
            price=product.price,
            rating=product.rating,
            reviews=product.reviews,
            sales_30d=product.sales_30d,
            stock=product.stock,
            captured_at=now,
        )
    )
    session.flush()
    return True


def collect_from_browser(
    url: str,
    wait: int = 0,
    session: Optional[Session] = None,
    renavigate: bool = True,
) -> Dict[str, Any]:
    """浏览一个 URL，顺手把页面上的商品数据采集入库。

    流程：
    1. 用「浏览商品」独立浏览器实例打开 URL（拿到渲染后的 DOM）；
    2. 若是商品详情页 → 抽详情数据入库；
    3. 若是榜单页 → 抽榜单条目入库（顺带把类目也记上）。

    Args:
        url: 目标 URL。
        wait: 额外等待秒数。
        session: 数据库会话；None 表示内部自开一个。
        renavigate: 是否重新导航。False 时直接抽取当前已打开的页面
            （用户刚浏览完就点「采集入库」的场景 —— 避免重复请求亚马逊）。

    Returns:
        ``{"ok": bool, "kind": "product"|"ranking"|"unknown",
        "saved": int, "message": str}``。
    """
    from app.core.database import session_scope

    from app.collectors.newreleases import EXTRACT_JS
    from app.collectors.product_detail import EXTRACT_PRODUCT_JS, parse_product_payload
    from app.services.browser import browser_service

    # 1) 打开页面（走浏览商品的独立实例）
    state = browser_service.state()
    if renavigate or not state.final_url:
        state = browser_service.navigate(url, wait=wait)
        if state.error:
            return {"ok": False, "kind": "unknown", "saved": 0, "message": state.error}

    final_url = state.final_url or url

    # 🔴 人机验证检测：亚马逊把风控挑战页重定向到 /checkpoint/continue。
    #    这时【不能】当成正常页面解析（URL 里没有 /dp/，会被误判成榜单页）。
    #    正确做法是明确告诉用户「请在浏览商品页手动过验证」——
    #    浏览商品实例是独立浏览器，人工过完验证后 cookie 落在 browse profile，
    #    后续采集就能继续。
    if "/checkpoint/" in final_url or "/captcha" in final_url.lower():
        return {
            "ok": False,
            "kind": "captcha",
            "saved": 0,
            "message": (
                "亚马逊要求人机验证。请在「浏览商品」页完成验证后重试，"
                "验证通过后本页会自动刷新。"
            ),
            "challenge_url": final_url,
        }

    is_detail = "/dp/" in final_url or "/gp/product/" in final_url

    # 2) 抽取（必须在浏览实例的 loop 内执行）
    from app.core.browser_runtime import browse_runtime

    async def _extract() -> Dict[str, Any]:
        page = browser_service._page
        if page is None:
            return {}
        try:
            if is_detail:
                return await page.evaluate(EXTRACT_PRODUCT_JS)
            return await page.evaluate(EXTRACT_JS)
        except Exception as exc:
            logger.warning("[browser-collect] 页面抽取失败：%s", exc)
            return {}

    payload = browse_runtime.submit(_extract, timeout=60)

    if not payload:
        return {
            "ok": False,
            "kind": "unknown",
            "saved": 0,
            "message": "页面抽取失败（页面可能未加载完成）",
        }

    if payload.get("reason") == "captcha":
        return {
            "ok": False,
            "kind": "unknown",
            "saved": 0,
            "message": "检测到验证码/机器人校验",
        }

    # 3) 入库
    saved = 0
    if is_detail:
        data = parse_product_payload(payload)
        if not data:
            return {
                "ok": False,
                "kind": "product",
                "saved": 0,
                "message": "未能从页面解析出商品信息",
            }
        if session is not None:
            persist_product_detail(session, data, source="browser")
            saved = 1
        else:
            with session_scope() as s:
                persist_product_detail(s, data, source="browser")
            saved = 1
        return {
            "ok": True,
            "kind": "product",
            "saved": saved,
            "message": f"已采集商品 {data.get('asin')} 入库",
            "data": data,
        }

    # 榜单页：把条目也入库（与后台采集共用同一批表）
    from app.collectors.newreleases import ScrapedItem, ScrapeResult
    from app.services import scout

    items = []
    for raw in payload.get("items", []) or []:
        if not raw.get("asin"):
            continue
        items.append(
            ScrapedItem(
                asin=raw["asin"],
                rank=raw.get("rank"),
                title=raw.get("title", "") or "",
                price=raw.get("price"),
                stars=raw.get("stars"),
                reviews=raw.get("reviews"),
                image=raw.get("image"),
                url=raw.get("url", "") or "",
                brand=raw.get("brand", "") or "",
                seller=raw.get("seller", "") or "",
                sales_30d=raw.get("sales30d"),
                revenue_30d=raw.get("revenue30d"),
                fba_fee=raw.get("fbaFee"),
                bsr=raw.get("bsr"),
                listed_days=raw.get("listedDays"),
                street_date=raw.get("streetDate", "") or "",
            )
        )
    if not items:
        return {"ok": False, "kind": "ranking", "saved": 0, "message": "页面未渲染出榜单条目"}

    from app.core.config import config

    import re

    # 🔴 目录归属必须来自页面 URL 的 zgbs/new-releases 结构：
    #    /zgbs/<slug>/<node>  或  /gp/new-releases/<slug>/<node>
    #    只按配置类目 URL 匹配，会把「顺路浏览」的商品归到错误的配置类目。
    cat_id = ""
    cat_name = payload.get("categoryName") or ""
    slug, node = "", ""
    m = re.search(r"/(?:zgbs|new-releases)/([a-z0-9-]+)/(\d+)", final_url, re.I)
    if m:
        slug, node = m.group(1), m.group(2)
        cat_id = f"{slug}-{node}"
    else:
        m2 = re.search(r"/(?:zgbs|new-releases)/([a-z0-9-]+)", final_url, re.I)
        if m2:
            slug = m2.group(1)
            cat_id = slug

    cats = config.get("categories", default=[]) or []
    if cat_id:
        for c in cats:
            if c.get("id") == cat_id:
                cat_name = c.get("name") or cat_name
                break
    else:
        # URL 里没有类目信息（如搜索页），才退回配置匹配
        for c in cats:
            if c.get("url") and c["url"].rstrip("/") == final_url.rstrip("/"):
                cat_id = c["id"]
                cat_name = c.get("name") or cat_name
                break
        if not cat_id:
            cat_id = "browser-browse"
            cat_name = cat_name or "浏览采集"

    result = ScrapeResult(
        category_id=cat_id,
        url=final_url,
        category_name=cat_name,
        items=items,
        stats={"mode": "browser"},
    )
    if session is not None:
        created, updated = scout.persist_scrape(session, result, None)
    else:
        with session_scope() as s:
            created, updated = scout.persist_scrape(s, result, None)
    saved = created + updated
    return {
        "ok": True,
        "kind": "ranking",
        "saved": saved,
        "message": f"已采集榜单条目 {saved} 条入库",
    }


def sync_login_state() -> Dict[str, Any]:
    """把「浏览商品」实例的 cookie 同步到「后台采集」实例。

    🔴 为什么需要这个（2026-12-08）：
       浏览商品与后台采集是两个独立浏览器实例（不共享 profile）——
       这是架构上的刻意分离（人工浏览不干扰无人值守采集）。
       但亚马逊的人机验证结果是【账号/IP 级】的：
       用户在浏览商品页手动过了验证，采集实例其实也能受益。

       所以这里提供一条【显式、可控】的同步通道：
       只有用户主动触发时才同步，不是自动共享。

    Returns:
        ``{"ok": bool, "synced": int, "message": str}``。
    """
    from app.core.browser_runtime import browse_runtime, get_runtime

    collect = get_runtime("collect")

    def _cookies() -> list:
        return browse_runtime.submit(
            browse_runtime._get_cookies, timeout=30
        ) or []

    def _apply(items: list) -> None:
        async def _do() -> None:
            ctx = await collect.get_context()
            await ctx.add_cookies(items)

        collect.submit(_do, timeout=30)

    try:
        if not browse_runtime.available():
            return {"ok": False, "synced": 0, "message": "浏览商品浏览器未启动"}
        cookies = _cookies()
        if not cookies:
            return {"ok": False, "synced": 0, "message": "浏览商品实例没有可同步的 cookie"}
        if not collect.ensure_browser():
            return {
                "ok": False,
                "synced": 0,
                "message": collect.status().get("error") or "采集浏览器不可用",
            }
        _apply(cookies)
        logger.info("[browser-collect] 已同步 %d 条 cookie 到采集实例", len(cookies))
        return {
            "ok": True,
            "synced": len(cookies),
            "message": f"已同步 {len(cookies)} 条登录态到采集实例",
        }
    except Exception as exc:
        logger.warning("[browser-collect] 同步登录态失败：%s", exc)
        return {"ok": False, "synced": 0, "message": f"同步失败：{exc}"}
