"""FastAPI 应用入口。

后端 FastAPI 统一挂载 API，前端独立静态资源。
同时内置 APScheduler 定时任务，实现 24 小时常驻运行。

启动方式::

    python run.py
    # 或
    uvicorn app.main:app --host 127.0.0.1 --port 8760
"""

from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import AsyncIterator

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api.routers import api_router
from app.core.config import BASE_DIR, LOG_DIR, WEB_DIR, config
from app.core.database import init_db, session_scope
from app.services import scout
from app.services.scheduler import scheduler

LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_DIR / "amzpilot.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("amzpilot")

# httpx 每次请求都打 INFO，噪音大且无用 —— 降到 WARNING
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# 全局调度器实例
apscheduler = BackgroundScheduler(timezone="Asia/Shanghai")


def _next_run_time() -> datetime:
    """下一轮采集时间（供前端展示）。"""
    interval = int(config.get("system", "schedule_interval_minutes", default=90) or 90)
    return datetime.now() + timedelta(minutes=interval)


def _scheduled_job() -> None:
    """定时采集任务。"""
    if not config.get("system", "enabled", default=True):
        logger.info("[scheduler] 系统已停用定时采集")
        return
    try:
        # 下一轮时间按「本轮开始 + 周期」算，和 APScheduler 的实际排期一致
        scheduler.set_next_run(_next_run_time())
        logger.info("[scheduler] 定时采集开始")
        result = scheduler.run_now("schedule")
        logger.info("[scheduler] 定时采集结束: %s", result.get("message"))
    except Exception as exc:
        logger.exception("[scheduler] 定时采集异常: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期：启动时建表并注册定时任务，关闭时优雅停止。"""
    # 🔴 先处理待应用的更新：此时旧 exe 已退出，可以安全覆盖自己
    try:
        from app.services.updater import apply_pending_update

        applied = apply_pending_update()
        if applied:
            logger.info("[updater] 已切换到新版本 v%s", applied)
    except Exception as exc:
        logger.warning("[updater] 待处理更新失败：%s", exc)

    # 代理：注入环境变量 + git 全局配置
    try:
        from app.core.proxy import setup_from_config

        proxy = setup_from_config()
        if proxy:
            logger.info("[proxy] 已启用代理：%s", proxy)
    except Exception as exc:
        logger.warning("[proxy] 代理配置失败：%s", exc)

    init_db()

    # 日志桥：把后端日志转发到前端「日志」面板（SSE 实时推送）
    try:
        from app.core.log_buffer import install_log_bridge

        install_log_bridge()
    except Exception as exc:
        logger.warning("[log] 日志桥安装失败：%s", exc)

    # 默认管理员账号（首次启动创建，初始密码随机生成）
    try:
        from app.core.auth import ensure_default_user

        result = ensure_default_user()
        if result.get("created"):
            logger.info("[auth] %s", result.get("message"))
            if result.get("password"):
                logger.info(
                    "[auth] 初始密码: %s（同时保存在 data/initial_password.txt）",
                    result["password"],
                )
    except Exception as exc:
        logger.warning("[auth] 初始化默认用户失败：%s", exc)

    with session_scope() as session:
        scout.sync_categories(session)
    logger.info("[amzpilot] 数据库就绪 v%s", __version__)

    interval = int(config.get("system", "schedule_interval_minutes", default=90) or 90)
    # 🔴 首次运行不能等整个周期（90 分钟）：服务起来后 1 分钟先跑一轮，
    #    否则用户看到「已启用」却永远没有采集动作（status.next_run_at 还是 null）。
    first_run = datetime.now() + timedelta(minutes=1)
    apscheduler.add_job(
        _scheduled_job,
        trigger=IntervalTrigger(minutes=interval, start_date=first_run),
        id="amzpilot_crawl",
        replace_existing=True,
        max_instances=1,
        coalesce=True,  # 错过的时间点不堆积
        misfire_grace_time=600,
    )
    apscheduler.start()
    scheduler.set_next_run(first_run)
    logger.info(
        "[amzpilot] 定时任务已启动，周期 %d 分钟，首轮 %s",
        interval,
        first_run.strftime("%H:%M"),
    )

    yield

    # 优雅停止：先通知业务任务收尾，再停调度器
    from app.core.shutdown import request_stop

    request_stop()
    apscheduler.shutdown(wait=True)

    # 🔴 关闭所有浏览器实例 —— 必须走正常关闭流程。
    #    强杀进程会让 Chromium 的 lockfile 留在 profile 里，
    #    下次启动直接秒退（表现为 "Connection closed while reading from the driver"）。
    try:
        from app.core.browser_runtime import close_all

        close_all()
        logger.info("[browser] 浏览器实例已关闭")
    except Exception as exc:
        logger.warning("[browser] 关闭浏览器失败：%s", exc)

    logger.info("[amzpilot] 已停止")


app = FastAPI(
    title="AmzPilot 选品库",
    description="Amazon New Releases 榜单实时采集与规则化选品系统（本地运行）",
    version=__version__,
    lifespan=lifespan,
)

# CORS：反代同源部署时其实不需要，但保留以便直连 API 端口做调试
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

# 统一异常处理：所有错误都转成 {success, message, data} 结构，
# 前端不必为不同错误形态写不同解析逻辑
from app.api.response import install_exception_handlers  # noqa: E402

install_exception_handlers(app)

# 页面与 API 的登录校验
from app.core.auth_gate import AuthGateMiddleware  # noqa: E402

app.add_middleware(AuthGateMiddleware)


@app.get("/api/health")
def health() -> dict:
    """健康检查。"""
    return {"success": True, "status": "ok", "version": __version__}


# ---------- 前端静态资源 ----------

if (WEB_DIR / "static").exists():
    app.mount(
        "/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static"
    )


@app.get("/")
def index() -> FileResponse:
    """前端入口页。"""
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=500, detail="前端资源缺失")
    return FileResponse(index_file)


@app.get("/login")
def login_page() -> FileResponse:
    """登录页。"""
    page = WEB_DIR / "login.html"
    if not page.exists():
        raise HTTPException(status_code=500, detail="登录页资源缺失")
    return FileResponse(page)


@app.get("/favicon.ico")
def favicon() -> Response:
    """站点图标（避免浏览器 404 噪音）。"""
    for candidate in (WEB_DIR / "favicon.ico", WEB_DIR / "static" / "favicon.svg"):
        if candidate.exists():
            return FileResponse(candidate)
    return Response(status_code=204)
