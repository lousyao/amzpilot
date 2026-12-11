"""
汇总并注册应用的 API 路由。
"""

import os

from fastapi import FastAPI


def init_routers(app: FastAPI, api_prefix: str = "/api/v1") -> None:
    """
    初始化路由

    :param app: 需要挂载路由的 FastAPI 应用
    :param api_prefix: v1 API 根路径，由启动组合根传入
    """
    from app.api.routers import API_V1_ROUTER_SPECS
    from app.api.servarr import arr_router
    from app.api.servcookie import cookie_router
    # 直接聚合端点路由，避免先构建兼容路由器再克隆到最终应用。
    for spec in API_V1_ROUTER_SPECS:
        app.include_router(
            spec.router,
            prefix=f"{api_prefix}{spec.prefix}",
            tags=list(spec.tags),
        )
    # Radarr、Sonarr路由
    app.include_router(arr_router, prefix="/api/v3")
    # CookieCloud路由
    app.include_router(cookie_router, prefix="/cookiecloud")
    # 前端静态资源：默认交给 nginx（MP 前后端分离）。
    # 只有显式设置 AMZ_SERVE_FRONTEND=1 时才由后端单端口托管（开发/离线兜底）。
    if os.environ.get("AMZ_SERVE_FRONTEND", "0").strip() == "1":
        from app.amz_frontend import install_frontend
        install_frontend(app)
