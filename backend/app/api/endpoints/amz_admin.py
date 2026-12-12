"""
Amazon 站点管理与采集控制接口。

- 站点 CRUD 沿用 MP 站点管理的字段语义（优先级、启用、Cookie/UA、代理、超时）。
- 采集使用 MP 的后台任务登记器与调度器，不阻塞 HTTP 请求。
"""

from __future__ import annotations

from datetime import datetime, timedelta
import asyncio
import json
import re
from typing import Annotated, Any, Optional

import httpx
import websocket
from fastapi import Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.context import (
    get_background_task_registry,
    resolve_background_task_registry,
)
from app.api.dependencies.auth import get_current_active_manage_user_async
from app.api.response import ResponseAPIRouter
from app.application.amz.collector import collect_site
from app.application.amz.site import (
    collect_enabled,
    ensure_canada_site,
    ensure_default_site,
    ensure_supplier_site,
    is_supplier_site,
    merged_settings,
    proxy_url,
    request_headers,
    run_to_dict,
    site_stats,
    site_to_dict,
)
from app.db.models.amz import AmzCategory, AmzProduct, AmzRun, AmzSite
from app.db.session import AsyncSessionFactory
from app.runtime.tasks import TaskRegistry
from app.schemas.amz import (
    AmzCategoryBatchUpdate,
    AmzCategoryUpdate,
    AmzCollectRequest,
    AmzSiteCollectToggle,
    AmzSitePayload,
)

router = ResponseAPIRouter()


async def _site_or_404(db: Any, site_id: int) -> AmzSite:
    """按 ID 读取站点，不存在时抛出统一 404。"""
    site = await db.get(AmzSite, site_id)
    if not site:
        raise HTTPException(status_code=404, detail=f"Amazon 站点 {site_id} 不存在")
    return site


def _read_chrome_cookie(domain_suffix: str, debug_port: int = 9222) -> str:
    """从本机 Chrome CDP 会话读取指定域名后缀的 Cookie。"""
    targets = httpx.get(f"http://127.0.0.1:{debug_port}/json", timeout=6).json()
    pages = [item for item in targets if item.get("type") == "page"]
    if not pages:
        raise RuntimeError("Chrome 没有可连接的页面")
    matched_page = next(
        (item for item in pages if domain_suffix in (item.get("url") or "")), None
    )
    # 没有该域名的标签页时，用任意页面也能拿到全域 Cookie（Network.getAllCookies）
    page = matched_page or pages[0]
    ws_url = page.get("webSocketDebuggerUrl")
    if not ws_url:
        raise RuntimeError("Chrome 页面没有 CDP WebSocket 地址")
    connection = websocket.create_connection(ws_url, timeout=8)
    try:
        connection.send(json.dumps({"id": 1, "method": "Network.getAllCookies"}))
        while True:
            message = json.loads(connection.recv())
            if message.get("id") != 1:
                continue
            cookies = message.get("result", {}).get("cookies", [])
            domain_cookies = [
                item
                for item in cookies
                if (item.get("domain") or "").lstrip(".").endswith(domain_suffix)
                and item.get("name")
                and item.get("value")
                and ";" not in item.get("value", "")
            ]
            return "; ".join(f"{item['name']}={item['value']}" for item in domain_cookies)
    finally:
        connection.close()


def _read_chrome_amazon_cookie(debug_port: int = 9222) -> str:
    """从本机 Chrome CDP 会话读取 Amazon Cookie（兼容旧调用）。"""
    return _read_chrome_cookie("amazon.com", debug_port)


@router.get("/sites", summary="站点列表（亚马逊站点 + 货源站点）")
async def list_amz_sites(
    _: Any = Depends(get_current_active_manage_user_async),
) -> list[dict[str, Any]]:
    """返回所有站点，含 Amazon 市场站点与 1688 货源站点及采集统计。"""
    async with AsyncSessionFactory() as db:
        await ensure_default_site(db)
        await ensure_canada_site(db)
        await ensure_supplier_site(db)
        sites = (
            await db.execute(select(AmzSite).order_by(AmzSite.pri.asc(), AmzSite.id.asc()))
        ).scalars().all()
        result = []
        for site in sites:
            stats = await site_stats(db, site.id)
            result.append(site_to_dict(site, stats))
        return result


@router.post("/sites/{site_id}/collect-toggle", summary="切换单站点采集开关")
async def toggle_site_collect(
    site_id: int,
    payload: AmzSiteCollectToggle,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """只切换「后台是否采集这个站点」，不动启用状态与其他配置。"""
    async with AsyncSessionFactory() as db:
        site = await _site_or_404(db, site_id)
        site.collect_enabled = bool(payload.enabled)
        await db.commit()
        await db.refresh(site)
        return site_to_dict(site, await site_stats(db, site.id))


@router.post("/sites", summary="新增 Amazon 站点")
async def create_amz_site(
    payload: AmzSitePayload,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """新增一个 Amazon 市场站点。"""
    async with AsyncSessionFactory() as db:
        existing = (
            await db.execute(select(AmzSite).where(AmzSite.marketplace == payload.marketplace.upper()))
        ).scalars().first()
        if existing:
            raise HTTPException(status_code=409, detail=f"市场 {payload.marketplace} 已存在")
        site = AmzSite(
            **payload.model_dump(exclude={"settings", "marketplace"}),
            marketplace=payload.marketplace.upper(),
            base_url=payload.base_url.rstrip("/"),
            settings=dict(payload.settings or {}),
        )
        db.add(site)
        try:
            await db.commit()
        except IntegrityError as error:
            await db.rollback()
            raise HTTPException(status_code=409, detail="站点配置冲突") from error
        await db.refresh(site)
        return site_to_dict(site)


@router.put("/sites/{site_id}", summary="更新 Amazon 站点")
async def update_amz_site(
    site_id: int,
    payload: AmzSitePayload,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """更新站点配置，保留未显式提交的空 Cookie。"""
    async with AsyncSessionFactory() as db:
        site = await _site_or_404(db, site_id)
        values = payload.model_dump(exclude={"settings"})
        for key, value in values.items():
            if key in {"marketplace"} and value:
                value = str(value).upper()
            if key == "base_url" and value:
                value = str(value).rstrip("/")
            setattr(site, key, value)
        site.settings = {**merged_settings(site), **(payload.settings or {})}
        await db.commit()
        await db.refresh(site)
        return site_to_dict(site, await site_stats(db, site.id))


@router.delete("/sites/{site_id}", summary="删除 Amazon 站点")
async def delete_amz_site(
    site_id: int,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """删除站点配置，不级联删除历史商品。"""
    async with AsyncSessionFactory() as db:
        site = await _site_or_404(db, site_id)
        await db.delete(site)
        await db.commit()
        return {"success": True}


@router.post("/sites/{site_id}/test", summary="测试站点连通性")
async def test_amz_site(
    site_id: int,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """用站点 Cookie/UA 访问目标页：亚马逊站点测榜单页，货源站点测首页。"""
    async with AsyncSessionFactory() as db:
        site = await _site_or_404(db, site_id)
        headers = request_headers(site)
        supplier = is_supplier_site(site)
        if supplier:
            target = site.base_url.rstrip("/") + "/"
        else:
            target = f"{site.base_url.rstrip('/')}/{str(merged_settings(site).get('category_root_path', '/gp/bestsellers')).lstrip('/')}"
        started = datetime.now()
        status_code = None
        title = ""
        captcha = False
        error_text = ""
        try:
            async with httpx.AsyncClient(
                headers=headers,
                timeout=site.timeout or 30,
                proxy=proxy_url(site),
                follow_redirects=True,
            ) as client:
                response = await client.get(target)
                status_code = response.status_code
                title_match = re.search(r"<title[^>]*>(.*?)</title>", response.text, re.I | re.S)
                title = title_match.group(1).strip()[:120] if title_match else ""
                lowered = response.text.lower()
                captcha = "captcha" in lowered or "enter the characters you see below" in lowered
                if supplier:
                    # 1688 的风控页关键词与 Amazon 不同
                    captcha = captcha or "punish" in lowered or "滑动验证" in response.text
                if response.status_code != 200:
                    error_text = f"HTTP {response.status_code}"
        except Exception as error:
            error_text = str(error)
        elapsed = round((datetime.now() - started).total_seconds() * 1000)
        success = bool(status_code == 200 and not captcha and not error_text)
        message = error_text or (f"连接正常：{title}" if title else "连接正常")
        site.last_test_at = datetime.now()
        site.last_test_ok = success
        site.last_error = "" if success else message
        await db.commit()
        return {
            "success": success,
            "status_code": status_code,
            "elapsed_ms": elapsed,
            "captcha": captcha,
            "title": title,
            "message": message,
        }


@router.post("/sites/{site_id}/browser-cookie", summary="从 Chrome 同步 Amazon Cookie")
async def sync_browser_cookie(
    site_id: int,
    debug_port: int = Query(default=9222, ge=1, le=65535),
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """读取本机 Chrome 的站点 Cookie 并写入站点，免手动复制。"""
    async with AsyncSessionFactory() as db:
        site = await _site_or_404(db, site_id)
        domain_suffix = (site.domain or "").lstrip(".").lower()
        if domain_suffix.startswith("www."):
            domain_suffix = domain_suffix[4:]
        try:
            cookie = await asyncio.to_thread(_read_chrome_cookie, domain_suffix, debug_port)
        except Exception as error:
            raise HTTPException(status_code=502, detail=f"读取 Chrome Cookie 失败：{error}") from error
        if not cookie:
            raise HTTPException(status_code=404, detail=f"Chrome 中没有找到 {domain_suffix} 的 Cookie")
        site.cookie = cookie
        site.last_error = ""
        await db.commit()
        return {"success": True, "cookie": cookie, "names": len(cookie.split(";"))}


@router.get("/collection/overview", summary="采集总览")
async def collection_overview(
    site_id: Optional[int] = Query(default=None),
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """返回采集站点、类目、商品和最近运行状态。"""
    async with AsyncSessionFactory() as db:
        await ensure_default_site(db)
        sites = (
            await db.execute(select(AmzSite).order_by(AmzSite.pri.asc(), AmzSite.id.asc()))
        ).scalars().all()
        # 采集页只列亚马逊站点，货源站点不参与商品采集
        sites = [site for site in sites if not is_supplier_site(site)]
        if site_id:
            sites = [site for site in sites if site.id == site_id]
        site_rows = []
        for site in sites:
            site_rows.append(site_to_dict(site, await site_stats(db, site.id)))
        runs = (
            await db.execute(select(AmzRun).order_by(AmzRun.started_at.desc()).limit(10))
        ).scalars().all()
        return {
            "sites": site_rows,
            "runs": [run_to_dict(run) for run in runs],
            "category_total": len(sites),
        }


@router.get("/collection/runs", summary="采集运行记录")
async def collection_runs(
    site_id: Optional[int] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    _: Any = Depends(get_current_active_manage_user_async),
) -> list[dict[str, Any]]:
    """按站点返回最近采集运行。"""
    async with AsyncSessionFactory() as db:
        statement = select(AmzRun).order_by(AmzRun.started_at.desc()).limit(limit)
        if site_id:
            statement = statement.where(AmzRun.site_id == site_id)
        runs = (await db.execute(statement)).scalars().all()
        return [run_to_dict(run) for run in runs]


@router.post("/collection/start", summary="启动 Amazon 采集")
async def start_collection(
    payload: AmzCollectRequest,
    task_registry: Annotated[TaskRegistry, Depends(get_background_task_registry)],
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """把采集放入 MP 后台任务登记器，立即返回运行已提交。"""
    # 进程被杀/重启会留下永远 running 的记录，导致手动采集一直 409。
    # 进入本次会话前先按「早于本进程」的规则收尾一次（只碰上一进程遗留的记录）。
    from app.application.amz.collector import recover_stale_runs

    await recover_stale_runs(only_previous_process=True)
    async with AsyncSessionFactory() as db:
        await ensure_default_site(db)
        if payload.site_id:
            site = await _site_or_404(db, payload.site_id)
            if is_supplier_site(site):
                raise HTTPException(status_code=409, detail="货源站点不参与 Amazon 商品采集")
            sites = [site]
        else:
            sites = (
                await db.execute(
                    select(AmzSite).where(AmzSite.is_active.is_(True)).order_by(AmzSite.pri)
                )
            ).scalars().all()
            # 未指定站点时只采「采集开关打开」的市场站点；
            # 采集关闭的站点（如默认关闭的加拿大）仍需显式选中才会采。
            sites = [
                site
                for site in sites
                if not is_supplier_site(site) and collect_enabled(site)
            ]
        if not sites:
            raise HTTPException(status_code=409, detail="没有启用的 Amazon 站点")
        running = (
            await db.execute(
                select(AmzRun).where(
                    AmzRun.site_id.in_([site.id for site in sites]),
                    AmzRun.status == "running",
                )
            )
        ).scalars().all()
        if running:
            raise HTTPException(status_code=409, detail="已有采集任务运行中，请等待完成或查看运行记录")
        site_ids = [site.id for site in sites]

    async def run_all() -> None:
        """串行执行多个站点，避免同一出口并发触发风控。"""
        for site_id in site_ids:
            await collect_site(
                site_id,
                mode=payload.mode,
                trigger="manual",
                max_categories=payload.max_categories,
            )

    resolve_background_task_registry(task_registry).create(
        run_all(), owner="api.amz.collection.start"
    )
    return {"success": True, "site_ids": site_ids, "mode": payload.mode}


@router.get("/categories", summary="Amazon 类目树")
async def list_categories(
    site_id: Optional[int] = Query(default=None),
    parent_id: Optional[str] = Query(default=None),
    leaf_only: bool = Query(default=False),
    limit: int = Query(default=5000, ge=1, le=5000),
    _: Any = Depends(get_current_active_manage_user_async),
) -> list[dict[str, Any]]:
    """返回扁平类目树，前端按 parent_id 组装树。"""
    async with AsyncSessionFactory() as db:
        await ensure_default_site(db)
        statement = select(AmzCategory).order_by(
            AmzCategory.level.asc(), AmzCategory.sort.asc(), AmzCategory.name.asc()
        )
        if site_id:
            statement = statement.where(AmzCategory.site_id == site_id)
        if parent_id is not None:
            statement = statement.where(AmzCategory.parent_node_id == parent_id)
        if leaf_only:
            statement = statement.where(AmzCategory.is_leaf.is_(True))
        rows = (await db.execute(statement.limit(limit))).scalars().all()
        return [
            {
                "id": row.id,
                "site_id": row.site_id,
                "node_id": row.node_id,
                "parent_node_id": row.parent_node_id,
                "name": row.name,
                "level": row.level,
                "slug": row.slug,
                "url": row.url,
                "is_leaf": row.is_leaf,
                "is_collect_enabled": row.is_collect_enabled,
                "priority": row.priority,
                "pinned_until": row.pinned_until.isoformat() if row.pinned_until else None,
                "product_count": row.product_count,
                "last_collected_at": row.last_collected_at.isoformat() if row.last_collected_at else None,
            }
            for row in rows
        ]


@router.patch("/categories/batch", summary="按目录树批量配置采集")
async def batch_update_categories(
    payload: AmzCategoryBatchUpdate,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """整组采集/跳过，父节点默认连带全部后代。

    采集器只读取叶子节点的开关。如果只关父节点，叶子仍然会被采集，
    所以这里按 parent_node_id 递归收集后代，保证「跳过整组」真正生效。
    """
    async with AsyncSessionFactory() as db:
        await ensure_default_site(db)
        statement = select(AmzCategory)
        if payload.site_id:
            statement = statement.where(AmzCategory.site_id == payload.site_id)
        else:
            site = (await db.execute(select(AmzSite).order_by(AmzSite.pri.desc(), AmzSite.id.asc()))).scalars().first()
            if site is None:
                return {"updated": 0}
            statement = statement.where(AmzCategory.site_id == site.id)
        rows = (await db.execute(statement)).scalars().all()

        if not rows:
            return {"updated": 0}

        children: dict[str, list[AmzCategory]] = {}
        for row in rows:
            if row.parent_node_id:
                children.setdefault(row.parent_node_id, []).append(row)

        selected = set(payload.node_ids)
        if payload.all:
            targets = set(rows)
        else:
            targets = {row for row in rows if row.node_id in selected}
            if payload.include_descendants:
                queue = list(targets)
                while queue:
                    parent = queue.pop()
                    for child in children.get(parent.node_id, []):
                        if child not in targets:
                            targets.add(child)
                            queue.append(child)
        if not targets:
            return {"updated": 0}

        for row in targets:
            row.is_collect_enabled = payload.is_collect_enabled
        await db.commit()
        return {
            "updated": len(targets),
            "is_collect_enabled": payload.is_collect_enabled,
            "all": payload.all,
        }


@router.patch("/categories/{category_id}", summary="配置类目采集")
async def update_category(
    category_id: int,
    payload: AmzCategoryUpdate,
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """切换类目采集/跳过，或设置置顶有效期。"""
    async with AsyncSessionFactory() as db:
        category = await db.get(AmzCategory, category_id)
        if not category:
            raise HTTPException(status_code=404, detail="类目不存在")
        if payload.is_collect_enabled is not None:
            category.is_collect_enabled = payload.is_collect_enabled
        if payload.priority is not None:
            category.priority = payload.priority
        if payload.pin_days is not None:
            if payload.pin_days <= 0:
                category.pinned_until = None
            else:
                category.pinned_until = datetime.now().replace(microsecond=0) + timedelta(
                    days=payload.pin_days
                )
        await db.commit()
        return {
            "id": category.id,
            "is_collect_enabled": category.is_collect_enabled,
            "priority": category.priority,
            "pinned_until": category.pinned_until.isoformat() if category.pinned_until else None,
        }


@router.get("/collection/products", summary="采集商品预览")
async def collection_products(
    site_id: Optional[int] = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    _: Any = Depends(get_current_active_manage_user_async),
) -> dict[str, Any]:
    """返回 MP 主库中已采集商品，供采集页验证入库结果。"""
    async with AsyncSessionFactory() as db:
        statement = select(AmzProduct).order_by(AmzProduct.last_seen.desc()).limit(limit)
        if site_id:
            statement = statement.where(AmzProduct.site_id == site_id)
        rows = (await db.execute(statement)).scalars().all()
        total_statement = select(func.count(AmzProduct.id))
        if site_id:
            total_statement = total_statement.where(AmzProduct.site_id == site_id)
        total = (await db.execute(total_statement)).scalar_one()
        return {
            "total": int(total or 0),
            "items": [
                {
                    "asin": row.asin,
                    "title": row.title,
                    "image_url": row.image_url,
                    "price": row.price,
                    "rating": row.rating,
                    "reviews": row.reviews,
                    "rank": row.rank,
                    "category_name": row.category_name,
                    "product_url": row.product_url,
                    "last_seen": row.last_seen.isoformat() if row.last_seen else None,
                }
                for row in rows
            ],
        }
