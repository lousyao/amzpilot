"""产品开发成本计算接口：全局配置、中行汇率、导出任务与下载历史。

和 ``amz_cost.py``（1688 货源成本）不是一回事：那条链路算的是单件采购价，
这里生成的是能直接下单/报关用的「产品开发成本计算」工作簿。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Optional

from fastapi import Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.context import get_background_task_registry
from app.api.dependencies.auth import get_current_active_manage_user_async
from app.api.response import ResponseAPIRouter
from app.application.amz import devcost
from app.application.amz.site import ensure_default_site
from app.db.models.amz import AmzCostExport, AmzSite
from app.db.session import AsyncSessionFactory
from app.runtime.tasks import TaskRegistry

router = ResponseAPIRouter()

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SettingsPayload(BaseModel):
    """成本管理全局配置。"""

    shipping_rate: Optional[float] = Field(default=None, ge=0, description="海运费（元/kg）")
    shipping_overrides: Optional[dict[str, float]] = Field(
        default=None, description="分国家海运费覆盖，键为 US/UK/DE/CA"
    )
    fx_mode: Optional[str] = Field(default=None, description="auto=中行牌价，manual=手填")
    fx_manual: Optional[dict[str, float]] = Field(default=None, description="手填汇率，1 外币 = N 元")


class ExportRow(BaseModel):
    """单个商品的补充成本，字段留空就用库里已有数据。"""

    asin: str
    purchase_price: Optional[float] = None
    price: Optional[float] = None
    length: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    weight: Optional[float] = None
    coupon_type: str = ""
    coupon_value: Optional[float] = None
    backend_fba: Optional[float] = None
    note: str = ""


class ExportPayload(BaseModel):
    asins: list[str] = Field(default_factory=list, description="要导出的 ASIN 列表")
    rows: list[ExportRow] = Field(default_factory=list, description="可选的单品成本补充")
    site_id: Optional[int] = None


async def _site(db: Any, site_id: Optional[int]) -> AmzSite:
    if site_id:
        site = (await db.execute(select(AmzSite).where(AmzSite.id == site_id))).scalars().first()
        if site is None:
            raise HTTPException(status_code=404, detail="站点不存在")
        return site
    return await ensure_default_site(db)


@router.get("/devcost/settings", summary="成本管理全局配置 + 汇率 + 最近导出")
async def get_devcost_settings(
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        site = await _site(db, site_id)
        settings = await devcost.get_settings(db, site.id)
        fx = await devcost.list_fx(db)
        recent = (
            (
                await db.execute(
                    select(AmzCostExport)
                    .where(AmzCostExport.site_id == site.id)
                    .order_by(AmzCostExport.created_at.desc())
                    .limit(5)
                )
            )
            .scalars()
            .all()
        )
        return {
            "site": {
                "id": site.id,
                "name": site.name,
                "marketplace": site.marketplace,
                "currency": site.currency,
            },
            "settings": settings,
            "fx": fx["items"],
            "recent": [await devcost.export_dict(row) for row in recent],
        }


@router.put("/devcost/settings", summary="保存成本管理全局配置")
async def save_devcost_settings(
    payload: SettingsPayload,
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        site = await _site(db, site_id)
        settings = await devcost.save_settings(db, site.id, payload.model_dump(exclude_none=True))
        return {"settings": settings}


@router.get("/devcost/fx", summary="当前汇率缓存")
async def get_fx(
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        return await devcost.list_fx(db)


@router.post("/devcost/fx/refresh", summary="立即刷新中行牌价")
async def refresh_fx(
    force: bool = Query(default=True),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    result = await devcost.refresh_fx(force=force)
    if not result.get("success"):
        raise HTTPException(status_code=502, detail=result.get("message") or "汇率刷新失败")
    async with AsyncSessionFactory() as db:
        return {"refresh": result, "fx": (await devcost.list_fx(db))["items"]}


@router.post("/devcost/exports", summary="生成成本表（后台渲染）")
async def create_export(
    payload: ExportPayload,
    task_registry: Annotated[TaskRegistry, Depends(get_background_task_registry)],
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    overrides = {row.asin.upper(): row.model_dump() for row in payload.rows}
    asins = payload.asins or list(overrides.keys())
    async with AsyncSessionFactory() as db:
        site = await _site(db, payload.site_id or site_id)
        try:
            export = await devcost.create_export(db, site, asins, overrides)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    task_registry.create(
        devcost.render_export(export.id),
        owner="api.amz.devcost_export",
        cancel_on_shutdown=False,
    )
    return await devcost.export_dict(export)


@router.get("/devcost/exports", summary="导出历史（最近 7 天）")
async def list_exports(
    site_id: Optional[int] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        await devcost.purge_expired(db)
        query = select(AmzCostExport).order_by(AmzCostExport.created_at.desc()).limit(limit)
        site = None
        if site_id:
            site = await _site(db, site_id)
            query = (
                select(AmzCostExport)
                .where(AmzCostExport.site_id == site.id)
                .order_by(AmzCostExport.created_at.desc())
                .limit(limit)
            )
        rows = (await db.execute(query)).scalars().all()
        return {"items": [await devcost.export_dict(row) for row in rows]}


@router.get("/devcost/exports/{export_id}", summary="单个导出任务状态")
async def get_export(
    export_id: int,
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        row = await db.get(AmzCostExport, export_id)
        if row is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return await devcost.export_dict(row)


@router.delete("/devcost/exports/{export_id}", summary="删除一条导出记录及其文件")
async def delete_export(
    export_id: int,
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        row = await db.get(AmzCostExport, export_id)
        if row is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if row.file_path:
            try:
                Path(row.file_path).unlink(missing_ok=True)
            except OSError:
                pass
        await db.delete(row)
        await db.commit()
        return {"deleted": export_id}


@router.get("/devcost/exports/{export_id}/download", summary="下载生成的成本表")
async def download_export(
    export_id: int,
    _: Any = Depends(get_current_active_manage_user_async),
) -> Any:
    async with AsyncSessionFactory() as db:
        row = await db.get(AmzCostExport, export_id)
        if row is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if row.status == "expired":
            raise HTTPException(status_code=410, detail="文件已过 7 天保留期，请重新生成")
        path = Path(row.file_path or "")
        if not path.is_file():
            raise HTTPException(status_code=404, detail="文件不存在，请重新生成")
        return FileResponse(
            path,
            filename=row.file_name or path.name,
            media_type=XLSX_MEDIA_TYPE,
        )
