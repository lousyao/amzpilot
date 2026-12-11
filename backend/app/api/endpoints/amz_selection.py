"""选品规则接口：扫描、待确认审批、详情复判。"""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import Depends, HTTPException
from sqlalchemy import select

from app.api.dependencies.auth import get_current_active_manage_user_async
from app.api.response import ResponseAPIRouter
from app.application.amz import selection
from app.db.models.amz import AmzLibraryItem, AmzProductDetail, AmzSite
from app.db.session import AsyncSessionFactory
from app.schemas.amz import AmzSelectionScanRequest

router = ResponseAPIRouter()


async def _resolve_site(db: Any, site_id: Optional[int]) -> AmzSite:
    """选品按站点隔离；未指定时取美国站。"""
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
    if site is None:
        raise HTTPException(status_code=409, detail="还没有可用的 Amazon 站点")
    return site


@router.get("/selection/overview", summary="选品规则总览")
async def selection_overview(
    site_id: Optional[int] = None,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """返回待确认/选品/拒绝计数、规则列表和内置词表。"""
    async with AsyncSessionFactory() as db:
        site = await _resolve_site(db, site_id)
        return await selection.selection_overview(db, site_id=site.id)


@router.post("/selection/scan", summary="按规则扫描商品")
async def scan_selection(
    payload: AmzSelectionScanRequest,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """扫描本地商品库，命中的进待确认库，并按上限排队抓详情。"""
    async with AsyncSessionFactory() as db:
        site = await _resolve_site(db, payload.site_id)
        if not payload.dry_run:
            await selection.purge_expired_selection(db, site_id=site.id)
        return await selection.scan_rules(
            db,
            site_id=site.id,
            rule_ids=payload.rule_ids or None,
            limit=payload.limit,
            queue_limit=0 if payload.dry_run else payload.queue_limit,
            dry_run=payload.dry_run,
        )


@router.post("/selection/pending/{asin}/approve", summary="待确认商品通过")
async def approve_pending(
    asin: str,
    site_id: Optional[int] = None,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """人工确认后把商品从待确认移入选品库。"""
    async with AsyncSessionFactory() as db:
        site = await _resolve_site(db, site_id)
        ok = await selection.approve_pending(db, site_id=site.id, asin=asin.strip().upper())
        await db.commit()
    if not ok:
        raise HTTPException(status_code=404, detail="待确认库里没有该 ASIN")
    return {"success": True, "asin": asin.upper()}


@router.post("/selection/pending/{asin}/reject", summary="待确认商品拒绝")
async def reject_pending(
    asin: str,
    site_id: Optional[int] = None,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """拒绝后打标记，后续扫描不会重复拉回。"""
    async with AsyncSessionFactory() as db:
        site = await _resolve_site(db, site_id)
        ok = await selection.reject_pending(db, site_id=site.id, asin=asin.strip().upper())
        await db.commit()
    if not ok:
        raise HTTPException(status_code=404, detail="待确认库里没有该 ASIN")
    return {"success": True, "asin": asin.upper()}


@router.post("/selection/recheck", summary="用已采集详情复判待确认商品")
async def recheck_pending(
    site_id: Optional[int] = None,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """把手动采过详情的待确认商品按详情字段再判一遍。"""
    checked = rejected = 0
    async with AsyncSessionFactory() as db:
        site = await _resolve_site(db, site_id)
        rows = (
            await db.execute(
                select(AmzLibraryItem, AmzProductDetail)
                .join(
                    AmzProductDetail,
                    (AmzProductDetail.site_id == AmzLibraryItem.site_id)
                    & (AmzProductDetail.asin == AmzLibraryItem.asin),
                )
                .where(
                    AmzLibraryItem.site_id == site.id,
                    AmzLibraryItem.library_kind == selection.LIB_PENDING,
                    AmzProductDetail.status == "ready",
                )
            )
        ).all()
        for item, detail in rows:
            extra: dict[str, Any] = {}
            if isinstance(detail.detail_json, str) and detail.detail_json.strip():
                try:
                    extra = json.loads(detail.detail_json)
                except ValueError:
                    extra = {}
            elif isinstance(detail.detail_json, dict):
                extra = detail.detail_json
            parsed = {
                "title": detail.title,
                "price": detail.price,
                "reviews": detail.reviews,
                "rating": detail.rating,
                "listed_days": extra.get("listed_days"),
            }
            result = await selection.recheck_pending(
                db, site_id=site.id, asin=item.asin, parsed=parsed
            )
            checked += 1
            if result == "rejected":
                rejected += 1
        await db.commit()
    return {"success": True, "checked": checked, "rejected": rejected}
