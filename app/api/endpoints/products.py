"""商品详情补全端点。

区分三类数据来源（前端要如实标注）：
- 原生字段：品牌 / BSR / 上架日期 / 包装尺寸（打开 /dp 页面就有）；
- 每日统计：价格区间、排名、评论增速（由 snapshots 序列算，见 /trend）；
- 第三方插件字段：近 30 天销量 / 销售额 / FBA 费用（需要浏览器插件）。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.response import ResponseAPIRouter
from app.core.database import get_db
from app.services import detail_enrich

router = ResponseAPIRouter()


@router.get("/products/enrich/status")
def enrich_status() -> Dict[str, Any]:
    """详情补全任务状态 + 字段覆盖率（pending / with_brand / with_bsr ...）。"""
    return detail_enrich.status()


@router.post("/products/enrich")
def start_enrich(
    limit: int = Query(60, ge=1, le=500),
    asin: Optional[str] = None,
) -> Dict[str, Any]:
    """后台补全商品详情（缺品牌 / BSR / 包装尺寸的商品优先）。"""
    asins = [asin] if asin else None
    started = detail_enrich.enrich_async(limit=limit, asins=asins)
    if not started:
        raise HTTPException(status_code=409, detail="详情补全任务正在进行中")
    return {"message": f"详情补全已启动（最多 {limit} 个商品）"}


@router.post("/products/ingest")
def ingest_from_extension(payload: Dict[str, Any]) -> Dict[str, Any]:
    """浏览器插件上报的商品数据（亚马逊详情页 / 榜单页）。

    🔴 与后台采集走同一套入库逻辑（persist_product_detail），
       所以插件上报不会产生第二套字段/第二套历史，快照来源标记为 extension。
       插件能拿到第三方面板（卖家精灵等）注入的销量/FBA 字段，
       这是纯服务端抓取拿不到的部分。
    """
    from app.core.database import session_scope
    from app.services.browser_collect import persist_product_detail

    asin = str(payload.get("asin") or "").strip().upper()
    if len(asin) != 10:
        raise HTTPException(status_code=400, detail="asin 缺失或格式不对")
    data = dict(payload)
    data["asin"] = asin
    with session_scope() as db:
        persist_product_detail(db, data, source="extension")
    return {"asin": asin, "saved": True}

@router.post("/products/{asin}/refresh")
def refresh_product(asin: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """同步刷新单个商品详情（详情抽屉「刷新详情」用，约 10 秒）。"""
    try:
        data = detail_enrich.enrich_one(asin)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"刷新失败：{exc}") from exc
    # 只回传原生字段，避免前端把「插件缺失」误解为采集失败
    return {
        "asin": data.get("asin"),
        "brand": data.get("brand"),
        "bsr": data.get("bsr"),
        "date_first_available": data.get("date_first_available"),
        "package_length_in": data.get("package_length_in"),
        "package_width_in": data.get("package_width_in"),
        "package_height_in": data.get("package_height_in"),
        "package_weight_lb": data.get("package_weight_lb"),
        "price": data.get("price"),
        "list_price": data.get("list_price"),
        "seller": data.get("seller"),
    }
