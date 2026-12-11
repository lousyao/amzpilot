"""1688 货源成本接口。

只服务选品库 / 自选库 / 竞品库三个库：其它 ASIN 一律拒绝，避免把全站商品
拖进 1688 取数。取数本身走后台任务，HTTP 不阻塞。
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Optional

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.context import get_background_task_registry
from app.api.dependencies.auth import get_current_active_manage_user_async
from app.api.response import ResponseAPIRouter
from app.application.amz import supplier
from app.application.amz.site import ensure_default_site
from app.db.models.amz import AmzSite
from app.db.session import AsyncSessionFactory
from app.runtime.log import logger
from app.runtime.tasks import TaskRegistry

router = ResponseAPIRouter()


class ConfirmPayload(BaseModel):
    """人工确认成本。"""

    offer_id: Optional[str] = Field(default=None, description="候选货源 id")
    cost_cny: Optional[float] = Field(default=None, description="采购单价（元）")
    freight_cny: Optional[float] = Field(default=None, description="头程/运费（元）")
    exchange_rate: float = Field(default=7.2, description="CNY→USD 汇率")
    note: str = ""


class BatchPayload(BaseModel):
    """批量取数：默认三库里还没跑过的商品。"""

    limit: int = Field(default=5, ge=1, le=50)
    site_id: Optional[int] = None


async def _market_site(db: Any, site_id: Optional[int]) -> AmzSite:
    if site_id:
        site = (await db.execute(select(AmzSite).where(AmzSite.id == site_id))).scalars().first()
        if site is None:
            raise HTTPException(status_code=404, detail="站点不存在")
        return site
    return await ensure_default_site(db)


def _offer_dict(offer: Any) -> dict[str, Any]:
    return {
        "offer_id": offer.offer_id,
        "url": offer.offer_url,
        "title": offer.offer_title,
        "image": offer.offer_image,
        "price_cny": offer.price_cny,
        "moq": offer.moq,
        "score": offer.match_score,
        "rank": offer.rank_no,
        "status": offer.status,
        "fetched_at": offer.fetched_at.isoformat() if offer.fetched_at else None,
    }


def _cost_dict(cost: Any) -> Optional[dict[str, Any]]:
    if cost is None:
        return None
    return {
        "asin": cost.asin,
        "status": cost.status,
        "match_type": cost.match_type,
        "offer_id": cost.offer_id,
        "offer_url": cost.offer_url,
        "offer_title": cost.offer_title,
        "offer_image": cost.offer_image,
        "cost_cny": cost.cost_cny,
        "freight_cny": cost.freight_cny,
        "exchange_rate": cost.exchange_rate,
        "cost_usd": cost.cost_usd,
        "margin_rate": cost.margin_rate,
        "note": cost.note,
        "updated_by": cost.updated_by,
        "updated_at": cost.updated_at.isoformat() if cost.updated_at else None,
        "fetched_at": cost.fetched_at.isoformat() if cost.fetched_at else None,
    }


@router.get("/cost/summary", summary="1688 成本总览")
async def cost_summary(
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        site = await _market_site(db, site_id)
        return await supplier.cost_summary(db, site_id=site.id)


@router.get("/cost/{asin}", summary="单个商品的 1688 成本与候选货源")
async def cost_detail(
    asin: str,
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        site = await _market_site(db, site_id)
        cost = await supplier.get_cost(db, site_id=site.id, asin=asin.upper())
        offers = await supplier.list_offers(db, site_id=site.id, asin=asin.upper())
        library = await supplier.asin_in_cost_libraries(db, site.id, asin.upper())
        return {
            "asin": asin.upper(),
            "library": library,
            "in_scope": bool(library),
            "cost": _cost_dict(cost),
            "offers": [_offer_dict(item) for item in offers],
        }


@router.post("/cost/{asin}/match", summary="给单个 ASIN 跑 1688 以图搜货")
async def match_single(
    asin: str,
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        site = await _market_site(db, site_id)
        supplier_site = await supplier.get_supplier_site(db)
        if supplier_site is None:
            raise HTTPException(status_code=400, detail="还没有 1688 货源站点，请先到站点管理添加")
        try:
            result = await supplier.match_asin(
                db, site=supplier_site, asin=asin, market_site_id=site.id
            )
        except PermissionError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except supplier.SupplierBlocked as error:
            raise HTTPException(status_code=429, detail=str(error)) from error
        except RuntimeError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return result


@router.post("/cost/{asin}/confirm", summary="人工确认成本（用某个报价或手填单价）")
async def confirm_cost(
    asin: str,
    payload: ConfirmPayload,
    site_id: Optional[int] = Query(default=None),
    user: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        site = await _market_site(db, site_id)
        try:
            cost = await supplier.confirm_offer(
                db,
                site_id=site.id,
                asin=asin,
                offer_id=payload.offer_id,
                cost_cny=payload.cost_cny,
                freight_cny=payload.freight_cny,
                exchange_rate=payload.exchange_rate,
                updated_by=getattr(user, "username", "") or "",
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return _cost_dict(cost)


@router.post("/cost/{asin}/reject", summary="忽略某条候选货源")
async def reject_offer(
    asin: str,
    offer_id: str = Query(...),
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        site = await _market_site(db, site_id)
        ok = await supplier.reject_offer(db, site_id=site.id, asin=asin.upper(), offer_id=offer_id)
        if not ok:
            raise HTTPException(status_code=404, detail="候选货源不存在")
        return {"success": True}


@router.post("/cost/batch", summary="批量取数：三库里未跑过的商品")
async def batch_match(
    payload: BatchPayload,
    task_registry: Annotated[TaskRegistry, Depends(get_background_task_registry)],
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        site = await _market_site(db, payload.site_id)
        supplier_site = await supplier.get_supplier_site(db)
        if supplier_site is None:
            raise HTTPException(status_code=400, detail="还没有 1688 货源站点")
        asins = await supplier.pending_asins(db, site_id=site.id, limit=payload.limit)
    if not asins:
        return {"success": True, "queued": 0, "message": "三库商品都已取过 1688"}

    async def _run() -> None:
        async with AsyncSessionFactory() as db:
            supplier_site_row = await supplier.get_supplier_site(db)
            if supplier_site_row is None:
                return
            for asin in asins:
                try:
                    await supplier.match_asin(
                        db, site=supplier_site_row, asin=asin, market_site_id=site.id
                    )
                except Exception as error:  # 单个失败不影响后续
                    logger.warning("[amz-1688] 批量取数 %s 失败：%s", asin, error)

    asyncio.create_task(_run())
    return {"success": True, "queued": len(asins), "asins": asins}
