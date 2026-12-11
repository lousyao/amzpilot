"""商品库接口：选品库、自选库、竞品库。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import Depends, HTTPException, Query
from sqlalchemy import func, select

from app.api.dependencies.auth import get_current_active_user_async
from app.api.response import ResponseAPIRouter
from app.application.amz.enrich import queue_detail, refresh_library_details_for_site
from app.application.amz.site import ensure_default_site
from app.db.models.amz import AmzLibraryItem, AmzProduct, AmzProductDetail, AmzSite
from app.db.session import AsyncSessionFactory
from app.schemas.amz import AmzLibraryAddRequest, AmzLibraryRefreshRequest

router = ResponseAPIRouter()

LibraryKind = Literal["selection", "watchlist", "competitor", "pending"]

_KIND_LABELS: dict[str, str] = {
    "selection": "选品库",
    "watchlist": "自选库",
    "competitor": "竞品库",
    "pending": "待确认",
}


def _item_to_dict(
    item: AmzLibraryItem,
    detail: Optional[AmzProductDetail] = None,
) -> dict[str, Any]:
    """商品库条目序列化，附带详情队列状态。"""
    return {
        "id": item.id,
        "site_id": item.site_id,
        "library_kind": item.library_kind,
        "asin": item.asin,
        "title": item.title or (f"{item.asin} · 详情待采集" if detail and detail.status == "pending" else ""),
        "image_url": item.image_url or "",
        "product_url": item.product_url or f"https://www.amazon.com/dp/{item.asin}",
        "price": item.price,
        "rating": item.rating,
        "reviews": item.reviews,
        "category_name": item.category_name or "",
        "note": item.note or "",
        "source": item.source,
        "detail_status": detail.status if detail else "missing",
        "detail_fetched_at": detail.fetched_at.isoformat() if detail and detail.fetched_at else None,
        "detail_error": (detail.last_error if detail else "") or "",
        "reviews_status": (detail.reviews_status if detail else "") or "",
        "has_full_detail": bool(detail and detail.status == "ready"),
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


async def _detail_map(
    db: Any,
    site_id: int,
    asins: list[str],
) -> dict[str, AmzProductDetail]:
    """批量读取商品详情队列状态。"""
    if not asins:
        return {}
    rows = (
        await db.execute(
            select(AmzProductDetail).where(
                AmzProductDetail.site_id == site_id,
                AmzProductDetail.asin.in_(asins),
            )
        )
    ).scalars().all()
    return {row.asin: row for row in rows}


async def _site_for_library(site_id: Optional[int]) -> AmzSite:
    """选品库按站点隔离；未指定时使用美国站。"""
    async with AsyncSessionFactory() as db:
        if site_id:
            site = await db.get(AmzSite, site_id)
            if site:
                return site
        site = (
            await db.execute(
                select(AmzSite)
                .where(AmzSite.marketplace == "US", AmzSite.is_active.is_(True))
                .order_by(AmzSite.pri.asc(), AmzSite.id.asc())
            )
        ).scalars().first()
        return site or await ensure_default_site(db)


@router.post("/libraries/refresh", summary="重新采集当前站点三库详情")
async def refresh_libraries(
    payload: AmzLibraryRefreshRequest,
    _: Any = Depends(get_current_active_user_async),
) -> dict[str, Any]:
    """把某个站点三库的 ASIN 重新排队采集完整详情。

    右上角切换国家后调用：只入队该站点的商品，不影响其他站点的后台调度。
    ``force=False`` 时 24 小时内已采好的详情直接沿用，只补采缺失的。
    """
    async with AsyncSessionFactory() as db:
        site = await _site_for_library(payload.site_id)
        site_id = site.id
        site_name = site.name
    kinds = [kind for kind in (payload.kinds or []) if kind in _KIND_LABELS]
    result = await refresh_library_details_for_site(
        site_id,
        kinds=kinds or ["selection", "watchlist", "competitor"],
        force=payload.force,
    )
    return {
        **result,
        "site_name": site_name,
        "message": (
            f"已把{site_name}的 {result['queued']} 个商品重新排入详情队列"
            if result["queued"]
            else f"{site_name}的三个商品库都还没有商品，先加 ASIN 再采集"
        ),
    }


@router.get("/libraries/{kind}", summary="商品库列表")
async def list_library(
    kind: LibraryKind,
    site_id: Optional[int] = Query(default=None),
    page: int = Query(default=1, ge=1),
    count: int = Query(default=30, ge=1, le=100),
    _: Any = Depends(get_current_active_user_async),
) -> dict[str, Any]:
    """按商品库类型返回分页列表。"""
    offset = (page - 1) * count
    async with AsyncSessionFactory() as db:
        site = await _site_for_library(site_id)
        total = (
            await db.execute(
                select(func.count(AmzLibraryItem.id)).where(
                    AmzLibraryItem.site_id == site.id,
                    AmzLibraryItem.library_kind == kind,
                )
            )
        ).scalar_one()
        rows = (
            await db.execute(
                select(AmzLibraryItem)
                .where(
                    AmzLibraryItem.site_id == site.id,
                    AmzLibraryItem.library_kind == kind,
                )
                .order_by(AmzLibraryItem.updated_at.desc(), AmzLibraryItem.id.desc())
                .offset(offset)
                .limit(count)
            )
        ).scalars().all()
        details = await _detail_map(db, site.id, [item.asin for item in rows])
    return {
        "kind": kind,
        "label": _KIND_LABELS[kind],
        "site_id": site.id,
        "page": page,
        "count": count,
        "total": int(total or 0),
        "items": [_item_to_dict(item, details.get(item.asin)) for item in rows],
    }


@router.post("/libraries/{kind}", summary="加入商品库")
async def add_library_item(
    kind: LibraryKind,
    payload: AmzLibraryAddRequest,
    _: Any = Depends(get_current_active_user_async),
) -> dict[str, Any]:
    """按 ASIN 加入商品库；本地没有商品也接收，并排队抓完整详情。

    这是 MP 订阅搜索改造后的行为：添加动作只负责登记和入队，真实 Amazon
    详情页请求由后台 worker 按站点间隔消费，避免前端请求被风控拖死。
    """
    asin = payload.asin.strip().upper()
    if not asin:
        raise HTTPException(status_code=422, detail="ASIN 不能为空")
    async with AsyncSessionFactory() as db:
        site = await _site_for_library(payload.site_id)
        product = (
            await db.execute(
                select(AmzProduct).where(
                    AmzProduct.site_id == site.id,
                    AmzProduct.asin == asin,
                )
            )
        ).scalars().first()
        item = (
            await db.execute(
                select(AmzLibraryItem).where(
                    AmzLibraryItem.site_id == site.id,
                    AmzLibraryItem.library_kind == kind,
                    AmzLibraryItem.asin == asin,
                )
            )
        ).scalars().first()
        if item is None:
            item = AmzLibraryItem(
                site_id=site.id,
                library_kind=kind,
                asin=asin,
                source="manual",
            )
            db.add(item)
        if product is not None:
            item.title = product.title or item.title
            item.image_url = product.image_url or item.image_url
            item.product_url = product.product_url or f"https://www.amazon.com/dp/{asin}"
            item.price = product.price
            item.rating = product.rating
            item.reviews = product.reviews
            item.category_name = product.category_name or item.category_name
        item.product_url = item.product_url or f"https://www.amazon.com/dp/{asin}"
        if payload.note:
            item.note = payload.note
        item.updated_at = datetime.now()

        detail = await queue_detail(
            db,
            site_id=site.id,
            asin=asin,
            source="manual",
            force=False,
        )
        queued = detail.status in {"pending", "fetching"} and not (
            detail.status == "ready"
            and detail.fetched_at
            and datetime.now() - detail.fetched_at < timedelta(hours=24)
        )
        await db.commit()
        await db.refresh(item)
        await db.refresh(detail)
    result = _item_to_dict(item, detail)
    result["queued"] = bool(queued)
    result["message"] = (
        "已加入，完整详情正在后台排队采集"
        if queued
        else "已加入，沿用 24 小时内已采集的完整详情"
    )
    return result


@router.delete("/libraries/{kind}/{asin}", summary="移出商品库")
async def remove_library_item(
    kind: LibraryKind,
    asin: str,
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_user_async),
) -> dict[str, Any]:
    """按 ASIN 移出指定商品库，不影响其他库。"""
    async with AsyncSessionFactory() as db:
        site = await _site_for_library(site_id)
        item = (
            await db.execute(
                select(AmzLibraryItem).where(
                    AmzLibraryItem.site_id == site.id,
                    AmzLibraryItem.library_kind == kind,
                    AmzLibraryItem.asin == asin.strip().upper(),
                )
            )
        ).scalars().first()
        if item is None:
            raise HTTPException(status_code=404, detail="商品库中没有该 ASIN")
        await db.delete(item)
        await db.commit()
    return {"success": True}


@router.get("/calendar", summary="商品库加入日历")
async def library_calendar(
    start: str = Query(description="窗口开始日期，YYYY-MM-DD，含当天"),
    end: str = Query(description="窗口结束日期，YYYY-MM-DD，不含当天"),
    kinds: str = Query(default="selection,watchlist,competitor", description="商品库类型，逗号分隔"),
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_user_async),
) -> dict[str, Any]:
    """把商品库的「加入记录」投影成按天聚合的日历事件。

    对应 MP 日历里电影上映 / 电视剧播出的角色：一件商品进入选品库、自选库或
    竞品库的日期，就是它在商品日历上的事件日期。窗口左闭右开，与 MP 一致。
    """
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d").date()
        end_date = datetime.strptime(end, "%Y-%m-%d").date()
    except ValueError as error:
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD") from error
    if end_date <= start_date:
        raise HTTPException(status_code=422, detail="结束日期必须晚于开始日期")

    wanted = [kind.strip() for kind in kinds.split(",") if kind.strip()]
    wanted = [kind for kind in wanted if kind in _KIND_LABELS]
    if not wanted:
        wanted = ["selection", "watchlist", "competitor"]

    async with AsyncSessionFactory() as db:
        site = await _site_for_library(site_id)
        rows = (
            await db.execute(
                select(AmzLibraryItem)
                .where(
                    AmzLibraryItem.site_id == site.id,
                    AmzLibraryItem.library_kind.in_(wanted),
                    AmzLibraryItem.created_at >= datetime.combine(start_date, datetime.min.time()),
                    AmzLibraryItem.created_at < datetime.combine(end_date, datetime.min.time()),
                )
                .order_by(AmzLibraryItem.created_at.asc(), AmzLibraryItem.id.asc())
            )
        ).scalars().all()

    days: dict[str, dict[str, Any]] = {}
    totals = {kind: 0 for kind in wanted}
    for item in rows:
        day_key = item.created_at.date().isoformat() if item.created_at else ""
        if not day_key:
            continue
        day = days.setdefault(day_key, {"date": day_key, "count": 0, "counts": {}, "items": []})
        day["count"] += 1
        day["counts"][item.library_kind] = day["counts"].get(item.library_kind, 0) + 1
        totals[item.library_kind] = totals.get(item.library_kind, 0) + 1
        day["items"].append(
            {
                "asin": item.asin,
                "title": item.title or item.asin,
                "image_url": item.image_url or "",
                "price": item.price,
                "rating": item.rating,
                "reviews": item.reviews,
                "library_kind": item.library_kind,
                "library_label": _KIND_LABELS.get(item.library_kind, item.library_kind),
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
        )

    return {
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "site_id": site.id,
        "kinds": wanted,
        "totals": totals,
        "total": sum(totals.values()),
        "days": sorted(days.values(), key=lambda day: day["date"]),
    }
