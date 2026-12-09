"""业务服务层：编排采集、入库、优选。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis import rules as rule_engine
from app.analysis import trend as trend_engine
from app.collectors.newreleases import NewReleasesCollector, ScrapeResult
from app.core.antiban import BudgetExceeded, CaptchaDetected, guard
from app.core.config import config
from app.models import Category, Product, Run, Selection, Snapshot
from app.services import catalog


# ---------------------------------------------------------------- 类目

def sync_categories(session: Session) -> List[Category]:
    """把配置里的类目同步到数据库。"""
    cats = config.get("categories", default=[]) or []
    existing = {c.id: c for c in session.execute(select(Category)).scalars()}
    for item in cats:
        row = existing.get(item["id"])
        if row is None:
            row = Category(id=item["id"])
            session.add(row)
        row.name = item.get("name", "")
        row.path = item.get("path", "")
        row.url = item.get("url", "")
        row.enabled = bool(item.get("enabled", True))
    session.flush()
    return list(session.execute(select(Category)).scalars())


# ---------------------------------------------------------------- 入库

def persist_scrape(
    session: Session,
    result: ScrapeResult,
    run_id: Optional[int] = None,
) -> Tuple[int, int]:
    """把抓取结果写入数据库。

    商品主表做 upsert（保留已有人工标记的 status/decision_note），
    同时为每个商品写一条快照用于趋势分析。

    Args:
        session: 数据库会话。
        result: 抓取结果。
        run_id: 关联的运行记录 ID。

    Returns:
        ``(新增商品数, 更新商品数)``。
    """
    cat = session.execute(
        select(Category).where(Category.id == result.category_id)
    ).scalar_one_or_none()
    if cat is None:
        # 🔴 类目必须先落库：Product.category_id 有外键约束指向 categories.id，
        #    类目不存在时插入商品会直接触发 FOREIGN KEY constraint failed。
        cat = Category(id=result.category_id, name=result.category_name or result.category_id)
        session.add(cat)
        session.flush()

    existing = {
        p.asin: p
        for p in session.execute(
            select(Product).where(Product.asin.in_([i.asin for i in result.items]))
        ).scalars()
    }

    created = 0
    updated = 0
    now = datetime.now()

    for item in result.items:
        product = existing.get(item.asin)
        if product is None:
            product = Product(asin=item.asin, status="new", site="us")
            session.add(product)
            created += 1
        else:
            updated += 1

        # 🔴 类目归属写关系表（以 ASIN 为业务主键，含祖先链）。
        #    products.category_id 只留作「最近一次采集」的展示字段，不再用于筛选。
        catalog.link_product(
            session,
            asin=item.asin,
            category_id=result.category_id,
            category_name=result.category_name or "",
            rank=item.rank,
        )

        product.title = item.title or product.title
        product.brand = item.brand or product.brand
        product.image_url = item.image or product.image_url
        product.product_url = item.url or product.product_url
        product.category_id = result.category_id
        product.category_name = result.category_name or product.category_name
        product.rank = item.rank
        product.price = item.price
        product.rating = item.stars
        product.reviews = item.reviews
        product.sales_30d = item.sales_30d
        product.sales_30d_child = item.sales_30d_child
        product.revenue_30d = item.revenue_30d
        product.fba_fee = item.fba_fee
        product.bsr = item.bsr
        product.street_date = item.street_date or product.street_date
        product.listed_days = item.listed_days
        product.seller = item.seller or product.seller
        product.variants = item.variants
        product.organic_terms = item.organic_terms
        product.last_seen = now

        # 快照：同一 run 内同一 ASIN 只写一条
        if run_id is not None:
            has = session.execute(
                select(Snapshot.id).where(
                    Snapshot.asin == item.asin, Snapshot.run_id == run_id
                )
            ).first()
            if has is None:
                session.add(
                    Snapshot(
                        asin=item.asin,
                        category_id=result.category_id,
                        category_node=catalog.parse_category(result.category_id)[0],
                        site="us",
                        run_id=run_id,
                        rank=item.rank,
                        price=item.price,
                        rating=item.stars,
                        reviews=item.reviews,
                        sales_30d=item.sales_30d,
                        captured_at=now,
                    )
                )

    session.flush()
    return created, updated


# ---------------------------------------------------------------- 优选

def select_products(
    session: Session,
    category_id: Optional[str] = None,
    limit: int = 60,
    rules: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """执行规则优选。

    流程：取商品 → 计算趋势 → 硬过滤 → 加权打分 → 排序 → 落库 Selection。

    Args:
        session: 数据库会话。
        category_id: 限定类目；None 表示全部。
        limit: 返回条数。
        rules: 规则配置，默认读全局。

    Returns:
        含 ``items`` / ``rejected`` / ``stats`` 的字典。
    """
    rules = rules if rules is not None else (config.get("rules", default={}) or {})

    stmt = select(Product)
    if category_id:
        # 🔴 走商品-类目关系表（含祖先汇总行），不再用会被覆盖的 category_id
        asins = catalog.asins_in_node(session, category_id)
        if asins:
            stmt = stmt.where(Product.asin.in_(asins))
        else:
            stmt = stmt.where(Product.category_id == category_id)
    products = list(session.execute(stmt).scalars())
    products.sort(key=lambda p: (p.rank if p.rank is not None else 10**6))

    items: List[Dict[str, Any]] = [product_to_dict(p) for p in products]

    # 趋势：需要快照历史
    threshold = int(rules.get("rank_rise_threshold") or 3)
    trend_map = trend_engine.analyze(session, rank_rise_threshold=threshold)
    trends = {asin: info.get("trend", "new") for asin, info in trend_map.items()}

    # 🔴 销量等历史派生指标来自数据库快照序列（不是单次抓取值）
    enrich_with_history(session, items)

    passed, rejected = rule_engine.evaluate(items, rules, trends)

    # 组装返回
    by_asin = {i["asin"]: i for i in items}
    out_items: List[Dict[str, Any]] = []
    for ev in passed[:limit]:
        raw = by_asin[ev.asin]
        enriched = dict(raw)
        enriched["score"] = round(ev.score, 2)
        enriched["score_detail"] = ev.detail_dict()
        enriched["trend"] = ev.trend
        enriched["trend_points"] = trend_map.get(ev.asin, {}).get("points", [])
        enriched["gross_margin"] = rule_engine.gross_margin(raw)
        out_items.append(enriched)

    rejected_out = [
        {
            "asin": item.get("asin"),
            "title": (item.get("title") or "")[:120],
            "price": item.get("price"),
            "reason": reason,
        }
        for item, reason in rejected[:200]
    ]

    # 落库优选结果
    rules_version = int(rules.get("version") or 1)
    for enriched in out_items:
        session.add(
            Selection(
                asin=enriched["asin"],
                title=enriched.get("title", ""),
                category_name=enriched.get("category_name", ""),
                score=enriched["score"],
                score_detail=json.dumps(enriched["score_detail"], ensure_ascii=False),
                rank=enriched.get("rank"),
                price=enriched.get("price"),
                sales_30d=enriched.get("sales_30d"),
                trend=enriched.get("trend", ""),
                rules_version=rules_version,
            )
        )

    stats = {
        "total_scanned": len(items),
        "passed": len(passed),
        "rejected": len(rejected),
        "returned": len(out_items),
        "rules_version": rules_version,
    }
    return {"items": out_items, "rejected": rejected_out, "stats": stats}


def product_to_dict(p: Product) -> Dict[str, Any]:
    """ORM 对象转字典。"""
    return {
        "asin": p.asin,
        "title": p.title,
        "brand": p.brand,
        "image_url": p.image_url,
        "product_url": p.product_url,
        "category_id": p.category_id,
        "category_name": p.category_name,
        "rank": p.rank,
        "price": p.price,
        "rating": p.rating,
        "reviews": p.reviews,
        "sales_30d": p.sales_30d,
        "sales_30d_child": p.sales_30d_child,
        "revenue_30d": p.revenue_30d,
        "fba_fee": p.fba_fee,
        "bsr": p.bsr,
        "bsr_root": p.bsr_root,
        "bsr_root_name": p.bsr_root_name,
        "bsr_sub": p.bsr_sub,
        "bsr_sub_name": p.bsr_sub_name,
        "street_date": p.street_date,
        "listed_days": p.listed_days,
        "seller": p.seller,
        "variants": p.variants,
        "organic_terms": p.organic_terms,
        # 浏览商品采集的实时字段
        "list_price": p.list_price,
        "availability": p.availability,
        "stock": p.stock,
        "merchant": p.merchant,
        "date_first_available": p.date_first_available,
        "browsed_at": p.browsed_at.isoformat() if p.browsed_at else None,
        "detail_at": p.detail_at.isoformat() if p.detail_at else None,
        "package_length_in": p.package_length_in,
        "package_width_in": p.package_width_in,
        "package_height_in": p.package_height_in,
        "package_weight_lb": p.package_weight_lb,
        "status": p.status,
        "first_seen": p.first_seen.isoformat() if p.first_seen else None,
        "last_seen": p.last_seen.isoformat() if p.last_seen else None,
    }


def enrich_with_history(
    session: Session,
    items: List[Dict[str, Any]],
    limit_per_asin: int = 30,
) -> List[Dict[str, Any]]:
    """用数据库历史快照给商品列表补充「历史派生指标」。

    🔴 用户要求（2026-12-08）：「展示的销量数据是数据库的」。
       所以列表里的销量不直接用单次抓取值，而是：
       - 有插件字段 → 用真实 sales_30d；
       - 无插件字段 → 用评论数增速反推的估算值（est_sales_30d）；
       - 附带出现次数、库存变化、日均增长。

    Args:
        session: 数据库会话。
        items: :func:`product_to_dict` 产出的商品字典列表。
        limit_per_asin: 每个 ASIN 参与计算的历史深度。

    Returns:
        补齐历史指标的同结构列表（入参对象被就地修改）。
    """
    from app.analysis import trend as trend_engine

    if not items:
        return items

    asins = [i.get("asin") for i in items if i.get("asin")]
    if not asins:
        return items

    history = trend_engine.load_history(session, asins, limit_per_asin=limit_per_asin)
    for item in items:
        snaps = history.get(item.get("asin", ""), [])
        if not snaps:
            item.setdefault("est_sales_30d", None)
            item.setdefault("sales_source", "none")
            item.setdefault("daily_growth", None)
            item.setdefault("review_delta", 0)
            item.setdefault("appearances", 0)
            item.setdefault("stock_delta", 0)
            continue
        info = trend_engine.compute_trend(snaps)
        item["est_sales_30d"] = info.get("est_sales_30d")
        item["sales_source"] = info.get("sales_source", "none")
        item["daily_growth"] = info.get("daily_growth")
        item["review_delta"] = info.get("review_delta", 0)
        item["appearances"] = info.get("appearances", len(snaps))
        item["stock_delta"] = info.get("stock_delta", 0)
        # 🔴 没有真实销量字段时，把估算值放到 sales_30d ——
        #    前端展示「销量」就用这个字段，不用改前端。
        if not item.get("sales_30d") and info.get("est_sales_30d"):
            item["sales_30d"] = info["est_sales_30d"]
    return items
