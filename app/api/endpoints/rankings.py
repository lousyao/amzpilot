"""榜单与优选相关端点。

按领域拆分路由（每个领域一个模块），便于后续按领域扩展新功能。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.response import ResponseAPIRouter
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import CategoryTreeNode, Product, ProductCategory
from app.schemas import ProductOut
from app.services import scout

router = ResponseAPIRouter()


def _repair_category_labels(db: Session, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """修正历史脏数据导致商品卡显示「New Releases」的问题。

    早期采集把榜单页标题当成了类目名，写进 ``products.category_name``，
    于是浏览商品卡片会显示 «New Releases»。这里在输出前用关系表
    ``product_categories`` 的直接节点名覆盖，只处理脏值，不动其他商品。
    """
    from sqlalchemy import select

    stale = [
        i for i in items
        if (i.get("category_name") or "").strip().lower() in ("", "new releases")
    ]
    if not stale:
        return items
    asins = [i["asin"] for i in stale if i.get("asin")]
    if not asins:
        return items
    rows = db.execute(
        select(ProductCategory.asin, CategoryTreeNode.name)
        .join(CategoryTreeNode, CategoryTreeNode.node_id == ProductCategory.node_id)
        .where(
            ProductCategory.asin.in_(asins),
            ProductCategory.is_direct.is_(True),
        )
    ).all()
    label = {asin: name for asin, name in rows if name}
    for item in stale:
        name = label.get(item.get("asin"))
        if name:
            item["category_name"] = name
    return items


@router.get("/rankings", response_model=List[ProductOut])
def list_rankings(
    db: Session = Depends(get_db),
    category_id: Optional[str] = Query(None, description="类目 ID，留空为全部"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> List[ProductOut]:
    """New Releases 榜单列表（按排名升序）。"""
    from sqlalchemy import select

    stmt = select(Product)
    if category_id:
        # 🔴 一律按关系表 product_categories 过滤：一个 ASIN 可属多个类目，
        #    products.category_id 只是「最后一次采集」的展示字段，会互相覆盖。
        from app.services import catalog

        asins = catalog.asins_in_node(db, category_id)
        if asins:
            stmt = stmt.where(Product.asin.in_(asins))
        else:
            # 兼容尚未迁移/关系表为空的老库
            from app.services import category_tree as tree_service

            ids = tree_service.match_category_ids(db, category_id)
            stmt = (
                stmt.where(Product.category_id.in_(ids))
                if ids
                else stmt.where(Product.category_id == category_id)
            )
    stmt = (
        stmt.order_by(Product.last_seen.desc(), Product.rank.asc().nullslast())
        .offset(offset)
        .limit(limit)
    )
    rows = list(db.execute(stmt).scalars())
    items = scout.enrich_with_history(db, [scout.product_to_dict(p) for p in rows])
    items = _repair_category_labels(db, items)
    return [ProductOut(**i) for i in items]


@router.get("/rankings/{asin}", response_model=ProductOut)
def get_ranking(asin: str, db: Session = Depends(get_db)) -> ProductOut:
    """单个商品详情。"""
    from sqlalchemy import select

    product = (
        db.execute(select(Product).where(Product.asin == asin))
        .scalar_one_or_none()
    )
    if product is None:
        raise HTTPException(status_code=404, detail=f"未找到 ASIN {asin}")
    item = scout.enrich_with_history(db, [scout.product_to_dict(product)])[0]
    item = _repair_category_labels(db, [item])[0]
    # 🔴 一个 ASIN 可同时属于多个类目（父类目 + 子类目），详情里列全，
    #    方便核对「这台商品到底挂在哪个 node 上」。
    from app.services import catalog

    item["categories"] = catalog.categories_for_asin(db, asin)
    return ProductOut(**item)


@router.post("/select")
def run_selection(
    category_id: Optional[str] = Query(None, description="类目 ID，留空为全部"),
    limit: int = Query(60, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """按用户配置做规则优选，返回排序后的候选清单。"""
    result = scout.select_products(db, category_id=category_id, limit=limit)
    return result
@router.get("/select")
def run_selection_get(
    category_id: Optional[str] = Query(None, description="类目 ID，留空为全部"),
    limit: int = Query(60, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """规则优选（GET 便捷入口，供前端只读列表使用）。"""
    result = scout.select_products(db, category_id=category_id, limit=limit)
    return result
@router.get("/trend/{asin}")
def get_trend(
    asin: str,
    db: Session = Depends(get_db),
    limit: int = Query(30, ge=2, le=200),
) -> Dict[str, Any]:
    """单个商品的排名/价格/销量走势。"""
    from app.analysis import trend as trend_engine
    from app.core.config import config

    threshold = int(config.get("rules", "rank_rise_threshold", default=3) or 3)
    history = trend_engine.load_history(db, [asin], limit_per_asin=limit)
    info = trend_engine.compute_trend(history.get(asin, []), threshold)
    return info
@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """仪表盘统计：库存 + 采集 + 失败 + 系统运行时长。"""
    import time
    from datetime import datetime

    from sqlalchemy import func, select

    from app.models import Run, Snapshot

    total = list(db.execute(select(Product)).scalars())
    snapshot_count = db.execute(select(func.count(Snapshot.id))).scalar_one()

    # 采集统计（runs 表）
    runs = list(db.execute(select(Run)).scalars())
    ok_runs = [r for r in runs if r.status == "success"]
    failed_runs = [r for r in runs if r.status == "failed"]
    items_collected = sum((r.items_total or 0) for r in ok_runs)

    # 系统运行时长：进程启动时间（用模块加载时间近似）
    boot_ts = getattr(get_stats, "_boot_ts", None)
    if boot_ts is None:
        boot_ts = time.time()
        get_stats._boot_ts = boot_ts  # type: ignore[attr-defined]
    uptime_seconds = int(time.time() - boot_ts)

    return {
        "products": len(total),
        "shortlisted": len([p for p in total if p.status == "shortlisted"]),
        "rejected": len([p for p in total if p.status == "rejected"]),
        "snapshots": snapshot_count,
        # 采集数据
        "runs_total": len(runs),
        "runs_ok": len(ok_runs),
        "runs_failed": len(failed_runs),
        "items_collected": items_collected,
        "last_run_at": max((r.started_at for r in runs), default=None).isoformat() if runs else None,
        # 系统运行时长
        "uptime_seconds": uptime_seconds,
        "process_started_at": datetime.fromtimestamp(boot_ts).isoformat(),
    }