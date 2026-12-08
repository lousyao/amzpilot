"""API 路由（v1）。

路由按资源拆分，统一挂载到 ``/api/v1`` 前缀。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.antiban import guard
from app.core.config import config
from app.core.database import get_db, session_scope
from app.models import Category, Product, Run
from app.schemas import (
    CategoryCreate,
    CategoryOut,
    GuardStatus,
    ProductOut,
    RulesOut,
    RulesUpdate,
    RunOut,
    SelectRequest,
    SystemConfigOut,
    SystemConfigUpdate,
)
from app.services import scout
from app.services.scheduler import scheduler

router = APIRouter(prefix="/api/v1", tags=["scout"])


# ---------------------------------------------------------------- 榜单

@router.get("/rankings", response_model=List[ProductOut])
def list_rankings(
    db: Session = Depends(get_db),
    category_id: Optional[str] = Query(None, description="类目 ID，留空为全部"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> List[ProductOut]:
    """New Releases 榜单列表（按排名升序）。"""
    stmt = select(Product)
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    stmt = stmt.order_by(
        Product.last_seen.desc(), Product.rank.asc().nullslast()
    ).offset(offset).limit(limit)
    rows = list(db.execute(stmt).scalars())
    return [ProductOut(**scout._product_to_dict(p)) for p in rows]


@router.get("/rankings/{asin}", response_model=ProductOut)
def get_ranking(asin: str, db: Session = Depends(get_db)) -> ProductOut:
    """单个商品详情。"""
    product = db.execute(select(Product).where(Product.asin == asin)).scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=404, detail=f"未找到 ASIN {asin}")
    return ProductOut(**scout._product_to_dict(product))


# ---------------------------------------------------------------- 优选

@router.post("/select")
def run_selection(
    payload: SelectRequest, db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """按用户配置做规则优选，返回排序后的候选清单。"""
    result = scout.select_products(
        db, category_id=payload.category_id, limit=payload.limit
    )
    return {"success": True, "data": result}


@router.get("/select")
def run_selection_get(
    category_id: Optional[str] = Query(None, description="类目 ID，留空为全部"),
    limit: int = Query(60, ge=1, le=500, description="返回条数上限"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """规则优选（GET 便捷入口，供前端只读列表使用）。"""
    result = scout.select_products(db, category_id=category_id, limit=limit)
    return {"success": True, "data": result}


# ---------------------------------------------------------------- 类目

@router.get("/categories", response_model=List[CategoryOut])
def list_categories(db: Session = Depends(get_db)) -> List[CategoryOut]:
    """列出采集类目。"""
    scout.sync_categories(db)
    rows = list(db.execute(select(Category).order_by(Category.name)).scalars())
    return [
        CategoryOut(
            id=c.id,
            name=c.name,
            path=c.path,
            url=c.url,
            enabled=c.enabled,
        )
        for c in rows
    ]


@router.post("/categories")
def add_category(payload: CategoryCreate) -> Dict[str, Any]:
    """新增采集类目。"""
    cats = config.get("categories", default=[]) or []
    if any(c.get("id") == payload.id for c in cats):
        raise HTTPException(status_code=409, detail="类目已存在")
    cats.append(payload.model_dump())
    config.replace_section("categories", cats)
    with session_scope() as session:
        scout.sync_categories(session)
    return {"success": True, "message": f"已添加类目 {payload.name or payload.id}"}


@router.delete("/categories/{category_id}")
def delete_category(category_id: str) -> Dict[str, Any]:
    """删除采集类目。"""
    cats = config.get("categories", default=[]) or []
    new_cats = [c for c in cats if c.get("id") != category_id]
    if len(new_cats) == len(cats):
        raise HTTPException(status_code=404, detail="类目不存在")
    config.replace_section("categories", new_cats)
    with session_scope() as session:
        scout.sync_categories(session)
    return {"success": True, "message": "已删除类目"}


@router.patch("/categories/{category_id}/toggle")
def toggle_category(category_id: str) -> Dict[str, Any]:
    """启用/停用类目。"""
    cats = config.get("categories", default=[]) or []
    found = False
    for c in cats:
        if c.get("id") == category_id:
            c["enabled"] = not c.get("enabled", True)
            found = True
            break
    if not found:
        raise HTTPException(status_code=404, detail="类目不存在")
    config.replace_section("categories", cats)
    with session_scope() as session:
        scout.sync_categories(session)
    return {"success": True, "message": "已更新类目状态"}


# ---------------------------------------------------------------- 规则配置

@router.get("/rules", response_model=RulesOut)
def get_rules() -> RulesOut:
    """读取当前筛选与权重规则。"""
    return RulesOut(**(config.get("rules", default={}) or {}))


@router.put("/rules")
def update_rules(payload: RulesUpdate) -> Dict[str, Any]:
    """更新规则配置（局部更新，未传字段保持不变）。"""
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    if patch:
        current = config.get("rules", default={}) or {}
        patch["version"] = int(current.get("version", 1)) + 1
    merged = config.update(patch, section="rules")
    return {"success": True, "message": "规则已保存", "data": merged}


# ---------------------------------------------------------------- 系统配置

@router.get("/system", response_model=SystemConfigOut)
def get_system_config() -> SystemConfigOut:
    """读取系统参数。"""
    return SystemConfigOut(**(config.get("system", default={}) or {}))


@router.put("/system")
def update_system_config(payload: SystemConfigUpdate) -> Dict[str, Any]:
    """更新系统参数。"""
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    merged = config.update(patch, section="system")

    # 代理改动立即生效（保存即生效，无需重启）：
    # 重写环境变量 + git 全局配置，否则要等重启才生效
    if any(k in patch for k in ("proxy_type", "proxy_host", "proxy_port")):
        try:
            from app.core.proxy import setup_from_config

            proxy = setup_from_config()
            merged["proxy_active"] = proxy or ""
        except Exception as exc:
            merged["proxy_error"] = str(exc)

    return {"success": True, "message": "系统参数已保存", "data": merged}


# ---------------------------------------------------------------- 任务

@router.post("/shutdown")
def shutdown_service() -> Dict[str, Any]:
    """优雅关闭服务。

    比「外部强杀进程」可靠得多：服务自己走 uvicorn 的优雅退出流程，
    正在跑的采集任务有机会收尾，不会留下半截事务。
    命令行 ``-c stop`` 优先调这个接口，超时后才强杀。
    """
    import threading

    from app.core.shutdown import request_stop

    request_stop()

    def _stop() -> None:
        # 给请求一个返回窗口，再让 uvicorn 收尾
        import time

        time.sleep(0.6)
        try:
            from app.main import app

            server = getattr(app.state, "server", None)
            if server is not None:
                server.should_exit = True
            else:
                # 拿不到 server 实例时，用信号让主进程退出
                import os
                import signal

                os.kill(os.getpid(), signal.SIGINT)
        except Exception:
            pass

    threading.Thread(target=_stop, daemon=True).start()
    return {"success": True, "message": "服务正在优雅关闭"}


@router.post("/run")
def trigger_run(payload: Optional[SelectRequest] = None) -> Dict[str, Any]:
    """立即触发一次采集（后台执行，接口立即返回）。"""
    category_ids = [payload.category_id] if payload and payload.category_id else None
    scheduler.run_in_background("manual")
    return {
        "success": True,
        "message": "采集任务已启动，完成后可在运行记录中查看",
        "category_ids": category_ids,
    }


@router.get("/runs", response_model=List[RunOut])
def list_runs(
    db: Session = Depends(get_db), limit: int = Query(30, ge=1, le=200)
) -> List[RunOut]:
    """采集运行记录。"""
    rows = list(
        db.execute(select(Run).order_by(Run.started_at.desc()).limit(limit)).scalars()
    )
    return [
        RunOut(
            id=r.id,
            started_at=r.started_at,
            finished_at=r.finished_at,
            status=r.status,
            trigger=r.trigger,
            categories_total=r.categories_total,
            categories_ok=r.categories_ok,
            items_total=r.items_total,
            message=r.message,
        )
        for r in rows
    ]


@router.get("/status")
def get_status() -> Dict[str, Any]:
    """系统运行状态 + 防风控状态。"""
    return {"success": True, "data": scheduler.status()}


@router.get("/guard", response_model=GuardStatus)
def get_guard() -> GuardStatus:
    """防风控状态。"""
    return GuardStatus(**guard.status())


# ---------------------------------------------------------------- 运行环境

@router.get("/runtime")
def get_runtime_status() -> Dict[str, Any]:
    """运行环境状态（浏览器内核是否就绪）。"""
    from app.core.runtime import status

    return {"success": True, "data": status()}


@router.post("/runtime/browser/deploy")
def deploy_browser_runtime(force: bool = Query(False)) -> Dict[str, Any]:
    """自动部署浏览器内核（首次运行时用）。

    用户不需要手工解压任何东西，程序自己下载并部署到 exe 同级的
    runtime/browsers 目录。
    """
    from app.core.runtime import deploy_browser
    from app.services.updater import REPO_SLUG

    result = deploy_browser(REPO_SLUG, force=force)
    return {"success": bool(result.get("ok")), "message": result.get("message", ""), "data": result}


# ---------------------------------------------------------------- 更新

@router.get("/update/check")
def check_update() -> Dict[str, Any]:
    """检查 GitHub 上是否有新版本。"""
    from app.services import updater

    info = updater.check_update()
    return {"success": True, "data": info.to_dict()}


@router.post("/update/apply")
def apply_update() -> Dict[str, Any]:
    """下载新版本并准备替换（下次启动生效）。"""
    from app.services import updater

    info = updater.check_update()
    if not info.has_update:
        return {"success": True, "message": "已是最新版本", "data": info.to_dict()}
    try:
        staged = updater.stage_update(info)
        return {
            "success": True,
            "message": f"v{info.latest_version} 已下载完成，重启程序后生效",
            "data": {**info.to_dict(), **staged},
        }
    except Exception as exc:
        return {"success": False, "message": f"更新失败：{exc}"}


# ---------------------------------------------------------------- 趋势

@router.get("/trend/{asin}")
def get_trend(
    asin: str,
    db: Session = Depends(get_db),
    limit: int = Query(30, ge=2, le=200),
) -> Dict[str, Any]:
    """单个商品的排名/价格/销量走势。"""
    from app.analysis import trend as trend_engine

    threshold = int(config.get("rules", "rank_rise_threshold", default=3) or 3)
    history = trend_engine.load_history(db, [asin], limit_per_asin=limit)
    info = trend_engine.compute_trend(history.get(asin, []), threshold)
    return {"success": True, "data": info}


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """库存统计。"""
    from sqlalchemy import func

    from app.models import Snapshot

    total = list(db.execute(select(Product)).scalars())
    snapshot_count = db.execute(
        select(func.count(Snapshot.id))
    ).scalar_one()
    return {
        "success": True,
        "data": {
            "products": len(total),
            "shortlisted": len([p for p in total if p.status == "shortlisted"]),
            "rejected": len([p for p in total if p.status == "rejected"]),
            "categories": len(config.enabled_categories()),
            "snapshots": snapshot_count,
        },
    }
