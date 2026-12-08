"""运行环境、任务控制与更新端点。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Query

from app.core.antiban import guard
from app.schemas import GuardStatus, RunOut
from app.services.scheduler import scheduler

router = APIRouter()


# ---------------------------------------------------------------- 任务

@router.post("/run")
def trigger_run(category_id: Optional[str] = Query(None)) -> Dict[str, Any]:
    """立即触发一次采集（后台执行，接口立即返回）。"""
    scheduler.run_in_background("manual")
    return {
        "success": True,
        "message": "采集任务已启动，完成后可在运行记录中查看",
        "category_id": category_id,
    }


@router.get("/runs", response_model=list)
def list_runs(limit: int = Query(30, ge=1, le=200)) -> list:
    """采集运行记录。"""
    from sqlalchemy import select

    from app.core.database import session_scope
    from app.models import Run

    with session_scope() as session:
        rows = list(
            session.execute(
                select(Run).order_by(Run.started_at.desc()).limit(limit)
            ).scalars()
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
            ).model_dump()
            for r in rows
        ]


@router.post("/shutdown")
def shutdown_service() -> Dict[str, Any]:
    """优雅关闭服务。

    比「外部强杀进程」可靠得多：服务自己走 uvicorn 的优雅退出流程，
    正在跑的采集任务有机会收尾，不会留下半截事务。
    """
    import threading

    from app.core.shutdown import request_stop

    request_stop()

    def _stop() -> None:
        import time

        time.sleep(0.6)
        try:
            from app.main import app

            server = getattr(app.state, "server", None)
            if server is not None:
                server.should_exit = True
            else:
                import os
                import signal

                os.kill(os.getpid(), signal.SIGINT)
        except Exception:
            pass

    threading.Thread(target=_stop, daemon=True).start()
    return {"success": True, "message": "服务正在优雅关闭"}


# ---------------------------------------------------------------- 状态

@router.get("/status")
def get_status() -> Dict[str, Any]:
    """系统运行状态 + 防风控状态。

    含「人机验证待处理」信息：后台采集撞到亚马逊验证时，
    前端据此显示「去处理验证」按钮，一键跳到浏览商品页人工放行。
    """
    data = scheduler.status()
    data["challenge"] = scheduler.last_challenge()
    return {"success": True, "data": data}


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
    """自动部署浏览器内核。

    精简版 exe 首次运行时内部调用，用户不需要手工解压任何东西。
    """
    from app.core.runtime import deploy_browser
    from app.services.updater import REPO_SLUG

    result = deploy_browser(REPO_SLUG, force=force)
    return {
        "success": bool(result.get("ok")),
        "message": result.get("message", ""),
        "data": result,
    }


# ---------------------------------------------------------------- 更新

@router.get("/update/check")
def check_update() -> Dict[str, Any]:
    """检查是否有新版本。"""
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
