"""
汇总仪表盘所需的服务统计、系统状态与活动数据。
"""

from typing import Annotated, Any, List, Optional
from datetime import datetime
import time

from fastapi import Depends
from sqlalchemy import func, select

from app.adapters.system.host import SystemUtils
from app.adapters.web.security.access import verify_apitoken
from app.api.context import get_api_runtime_config, resolve_api_runtime_config
from app.api.dependencies.auth import get_current_active_superuser
from app.api.dependencies.dashboard import sample_downloader
from app.api.dependencies.history import get_dashboard_query_service
from app.api.response import (
    CompatibleCountParam,
    CompatiblePageParam,
    ResponseAPIRouter,
)
from app.application.configuration import ApiRuntimeConfig
from app.application.dashboard import DashboardQueryService
from app.application.scheduling import get_scheduler
from app.chain.dashboard import DashboardChain
from app.db.models.amz import AmzLibraryItem, AmzProduct
from app.db.session import AsyncSessionFactory
from app.runtime.execution import run_in_threadpool
from app.schemas.dashboard import DashboardMemoryInfo as _SchemaDashboardMemoryInfo
from app.schemas.dashboard import DashboardSystemInfo as _SchemaDashboardSystemInfo
from app.schemas.dashboard import DownloaderInfo as _SchemaDownloaderInfo
from app.schemas.dashboard import ProcessInfo as _SchemaProcessInfo
from app.schemas.dashboard import ScheduleInfo as _SchemaScheduleInfo
from app.schemas.dashboard import ScheduleProgress as _SchemaScheduleProgress
from app.schemas.dashboard import Statistic as _SchemaStatistic
from app.schemas.dashboard import Storage as _SchemaStorage
from app.schemas.response import Response as _SchemaResponse

router = ResponseAPIRouter()

# 仪表盘商品统计缓存：key 为站点 ID（0 = 全站汇总）
_STAT_CACHE: dict[int, tuple[float, Any]] = {}
_STAT_TTL = 60.0


def _build_storage() -> _SchemaStorage:
    """
    构建本地存储空间信息。
    """
    return DashboardChain().storage()


def _build_downloader(
    name: Optional[str] = None,
    *,
    btrfs_fsid_dedup: bool = False,
) -> _SchemaDownloaderInfo:
    """
    使用共用采样口径构建下载器统计，保持普通页面的宽容来源语义。

    :param name: 下载器名称，None 表示全部
    :param btrfs_fsid_dedup: 当前请求的 Btrfs 文件系统去重配置
    :return: 原仪表盘的全局字节统计与本地目录可用容量
    """
    return sample_downloader(name, btrfs_fsid_dedup=btrfs_fsid_dedup)


async def _build_amz_selection_statistic(site_id: Optional[int] = None) -> _SchemaStatistic:
    """仪表盘使用 Amazon 商品库统计：三个商品库 + 全库采集总量。

    ``site_id`` 有值时只统计该站点（右上角切换国家后按国显示）。
    整库商品有十几万行，且详情 worker 一直在写库，这里做 60 秒进程内缓存，
    避免每次进仪表盘都被慢查询和写锁拖住。
    """
    cache_key = int(site_id or 0)
    cached = _STAT_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < _STAT_TTL:
        return cached[1]
    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    lib_scope = [AmzLibraryItem.site_id == site_id] if site_id else []
    product_scope = [AmzProduct.site_id == site_id] if site_id else []
    async with AsyncSessionFactory() as db:
        totals = {
            str(kind): int(count or 0)
            for kind, count in (
                await db.execute(
                    select(AmzLibraryItem.library_kind, func.count(AmzLibraryItem.id))
                    .where(*lib_scope)
                    .group_by(AmzLibraryItem.library_kind)
                )
            ).all()
        }
        monthly = {
            str(kind): int(count or 0)
            for kind, count in (
                await db.execute(
                    select(AmzLibraryItem.library_kind, func.count(AmzLibraryItem.id))
                    .where(AmzLibraryItem.created_at >= month_start, *lib_scope)
                    .group_by(AmzLibraryItem.library_kind)
                )
            ).all()
        }
        product_total = int(
            (await db.execute(select(func.count(AmzProduct.id)).where(*product_scope))).scalar_one_or_none() or 0
        )
        product_month = int(
            (
                await db.execute(
                    select(func.count(AmzProduct.id)).where(
                        AmzProduct.first_seen >= month_start, *product_scope
                    )
                )
            ).scalar_one_or_none()
            or 0
        )

    result = _SchemaStatistic(
        movie_count=totals.get("selection", 0),
        tv_count=totals.get("watchlist", 0),
        music_count=totals.get("competitor", 0),
        episode_count=product_total,
        movie_count_month=monthly.get("selection", 0),
        tv_count_month=monthly.get("watchlist", 0),
        music_count_month=monthly.get("competitor", 0),
        episode_count_month=product_month,
    )
    _STAT_CACHE[cache_key] = (time.time(), result)
    return result


@router.get("/statistic", summary="媒体数量统计", response_model=_SchemaStatistic)
async def statistic(
    name: Optional[str] = None,
    site_id: Optional[int] = None,
    service: DashboardQueryService = Depends(get_dashboard_query_service),
    _: Any = Depends(get_current_active_superuser),
) -> Any:
    """
    仪表盘显示选品库/自选库/竞品库和全部采集商品数量；指定媒体服务名时仍返回媒体服务统计。
    ``site_id`` 指定时按站点统计，未指定则汇总全部站点。
    """
    if name:
        return service.statistic(name)
    return await _build_amz_selection_statistic(site_id)


@router.get(
    "/statistic2", summary="媒体数量统计（API_TOKEN）", response_model=_SchemaStatistic
)
def statistic2(
    _: Annotated[str, Depends(verify_apitoken)],
    service: DashboardQueryService = Depends(get_dashboard_query_service),
) -> Any:
    """
    查询媒体数量统计信息 API_TOKEN认证（?token=xxx）
    """
    return service.statistic()


@router.get("/storage", summary="本地存储空间", response_model=_SchemaStorage)
def storage(_: Any = Depends(get_current_active_superuser)) -> Any:
    """
    查询本地存储空间信息
    """
    return _build_storage()


@router.get(
    "/storage2", summary="本地存储空间（API_TOKEN）", response_model=_SchemaStorage
)
def storage2(_: Annotated[str, Depends(verify_apitoken)]) -> Any:
    """
    查询本地存储空间信息 API_TOKEN认证（?token=xxx）
    """
    return _build_storage()


@router.get("/processes", summary="进程信息", response_model=List[_SchemaProcessInfo])
def processes(_: Any = Depends(get_current_active_superuser), page: CompatiblePageParam = None, count: CompatibleCountParam = None) -> Any:
    """
    查询进程信息
    """
    return SystemUtils.processes()


@router.get("/system", summary="系统摘要信息", response_model=_SchemaDashboardSystemInfo)
def system_info(_: Any = Depends(get_current_active_superuser)) -> Any:
    """
    查询仪表板系统摘要信息
    """
    return SystemUtils.dashboard_system_info()


@router.get("/downloader", summary="下载器信息", response_model=_SchemaDownloaderInfo)
def downloader(
    name: Optional[str] = None,
    runtime_config: ApiRuntimeConfig = Depends(get_api_runtime_config),
    _: Any = Depends(get_current_active_superuser),
) -> Any:
    """
    查询下载器信息
    """
    runtime_config = resolve_api_runtime_config(runtime_config)
    return _build_downloader(
        name,
        btrfs_fsid_dedup=runtime_config.btrfs_fsid_dedup,
    )


@router.get(
    "/downloader2",
    summary="下载器信息（API_TOKEN）",
    response_model=_SchemaDownloaderInfo,
)
def downloader2(
    _: Annotated[str, Depends(verify_apitoken)],
    runtime_config: ApiRuntimeConfig = Depends(get_api_runtime_config),
) -> Any:
    """
    查询下载器信息 API_TOKEN认证（?token=xxx）
    """
    runtime_config = resolve_api_runtime_config(runtime_config)
    return _build_downloader(
        btrfs_fsid_dedup=runtime_config.btrfs_fsid_dedup,
    )


@router.get("/schedule", summary="后台服务", response_model=List[_SchemaScheduleInfo])
async def schedule(_: Any = Depends(get_current_active_superuser), page: CompatiblePageParam = None, count: CompatibleCountParam = None) -> Any:
    """
    查询后台服务信息
    """
    # 同步 list() 内含同步进度读取，放到线程池执行避免阻塞事件循环
    return await run_in_threadpool(get_scheduler().list)


@router.get(
    "/schedule/{job_id}/progress",
    summary="后台服务进度",
    response_model=_SchemaResponse[_SchemaScheduleProgress],
)
async def schedule_progress(
    job_id: str, _: Any = Depends(get_current_active_superuser)
) -> Any:
    """
    查询指定后台服务的执行进度。
    """
    # 异步进度后端读取，避免同步 Redis 调用阻塞事件循环
    progress = await get_scheduler().aget_progress(job_id)
    if not progress:
        return _SchemaResponse(success=False, message="后台服务不存在")
    return _SchemaResponse(success=True, data=progress.model_dump())


@router.get(
    "/schedule2",
    summary="后台服务（API_TOKEN）",
    response_model=List[_SchemaScheduleInfo],
)
async def schedule2(_: Annotated[str, Depends(verify_apitoken)], page: CompatiblePageParam = None, count: CompatibleCountParam = None) -> Any:
    """
    查询下载器信息 API_TOKEN认证（?token=xxx）
    """
    # 同步 list() 内含同步进度读取，放到线程池执行避免阻塞事件循环
    return await run_in_threadpool(get_scheduler().list)


@router.get(
    "/schedule2/{job_id}/progress",
    summary="后台服务进度（API_TOKEN）",
    response_model=_SchemaResponse[_SchemaScheduleProgress],
)
async def schedule_progress2(
    job_id: str, _: Annotated[str, Depends(verify_apitoken)]
) -> Any:
    """
    查询指定后台服务的执行进度 API_TOKEN认证（?token=xxx）
    """
    # 异步进度后端读取，避免同步 Redis 调用阻塞事件循环
    progress = await get_scheduler().aget_progress(job_id)
    if not progress:
        return _SchemaResponse(success=False, message="后台服务不存在")
    return _SchemaResponse(success=True, data=progress.model_dump())


@router.get("/transfer", summary="文件整理统计", response_model=List[int])
async def transfer(
    days: Optional[int] = 7,
    service: DashboardQueryService = Depends(get_dashboard_query_service),
    _: Any = Depends(get_current_active_superuser),
    page: CompatiblePageParam = None,
    count: CompatibleCountParam = None,
) -> Any:
    """
    查询文件整理统计信息
    """
    return await service.transfer(days or 7)


@router.get("/cpu", summary="获取当前CPU使用率", response_model=float)
def cpu(_: Any = Depends(get_current_active_superuser)) -> Any:
    """
    获取当前CPU使用率
    """
    return SystemUtils.cpu_usage()


@router.get("/cpu2", summary="获取当前CPU使用率（API_TOKEN）", response_model=float)
def cpu2(_: Annotated[str, Depends(verify_apitoken)]) -> Any:
    """
    获取当前CPU使用率 API_TOKEN认证（?token=xxx）
    """
    return SystemUtils.cpu_usage()


@router.get(
    "/memory",
    summary="获取当前应用与系统内存信息",
    response_model=_SchemaDashboardMemoryInfo,
)
def memory(_: Any = Depends(get_current_active_superuser)) -> Any:
    """
    获取当前应用与系统内存信息
    """
    return SystemUtils.memory_usage()


@router.get(
    "/memory2",
    summary="获取当前应用与系统内存信息（API_TOKEN）",
    response_model=_SchemaDashboardMemoryInfo,
)
def memory2(_: Annotated[str, Depends(verify_apitoken)]) -> Any:
    """
    获取当前应用与系统内存信息 API_TOKEN认证（?token=xxx）
    """
    return SystemUtils.memory_usage()


@router.get("/network", summary="获取当前网络流量", response_model=List[int])
def network(_: Any = Depends(get_current_active_superuser), page: CompatiblePageParam = None, count: CompatibleCountParam = None) -> Any:
    """
    获取当前网络流量（上行和下行流量，单位：bytes/s）
    """
    return SystemUtils.network_usage()


@router.get(
    "/network2", summary="获取当前网络流量（API_TOKEN）", response_model=List[int]
)
def network2(_: Annotated[str, Depends(verify_apitoken)], page: CompatiblePageParam = None, count: CompatibleCountParam = None) -> Any:
    """
    获取当前网络流量 API_TOKEN认证（?token=xxx）
    """
    return SystemUtils.network_usage()
