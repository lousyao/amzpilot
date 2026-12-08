"""榜单与优选相关端点。

按领域拆分路由（每个领域一个模块），便于后续按领域扩展新功能。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import Product
from app.schemas import ProductOut
from app.services import scout

router = APIRouter()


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
        stmt = stmt.where(Product.category_id == category_id)
    stmt = (
        stmt.order_by(Product.last_seen.desc(), Product.rank.asc().nullslast())
        .offset(offset)
        .limit(limit)
    )
    rows = list(db.execute(stmt).scalars())
    return [ProductOut(**scout.product_to_dict(p)) for p in rows]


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
    return ProductOut(**scout.product_to_dict(product))


@router.post("/select")
def run_selection(
    category_id: Optional[str] = Query(None, description="类目 ID，留空为全部"),
    limit: int = Query(60, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """按用户配置做规则优选，返回排序后的候选清单。"""
    result = scout.select_products(db, category_id=category_id, limit=limit)
    return {"success": True, "data": result}


@router.get("/select")
def run_selection_get(
    category_id: Optional[str] = Query(None, description="类目 ID，留空为全部"),
    limit: int = Query(60, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """规则优选（GET 便捷入口，供前端只读列表使用）。"""
    result = scout.select_products(db, category_id=category_id, limit=limit)
    return {"success": True, "data": result}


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
    return {"success": True, "data": info}


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """库存统计。"""
    from sqlalchemy import func, select

    from app.models import Snapshot

    total = list(db.execute(select(Product)).scalars())
    snapshot_count = db.execute(select(func.count(Snapshot.id))).scalar_one()
    return {
        "success": True,
        "data": {
            "products": len(total),
            "shortlisted": len([p for p in total if p.status == "shortlisted"]),
            "rejected": len([p for p in total if p.status == "rejected"]),
            "snapshots": snapshot_count,
        },
    }
