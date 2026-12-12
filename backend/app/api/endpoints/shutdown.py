"""
提供本机启动器使用的优雅停止入口。

面板「停止服务」优先 `POST /api/v1/shutdown`：后端收到后按 MP 的 `request_shutdown`
发布协作停止标志，Uvicorn 走正常退出流程（关闭 lifespan、数据库落盘、释放浏览器内核），
比 AttachConsole + Ctrl+Break 可靠——`CreateNoWindow` 启动的后端没有控制台，
附加控制台必然失败（错误码 6），只能强杀，表现就是"无法优雅退出"。

安全边界：只接受本机回环直连。经 nginx 反代进来的请求一定带 `X-Nginx-Proxy` /
`X-Real-IP` / `X-Forwarded-For`，这类请求一律拒绝，避免站点端口被外部拿来停服务。
"""

import asyncio

from fastapi import HTTPException, Request

from app.api.response import ResponseAPIRouter
from app.schemas.response import Response as _SchemaResponse

router = ResponseAPIRouter()

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
# 先让响应回到面板，再触发退出，避免面板拿到连接重置而误判失败
_SHUTDOWN_DELAY_SECONDS = 0.6


async def _delayed_shutdown() -> None:
    """等响应发出后请求 Uvicorn 优雅退出。"""
    await asyncio.sleep(_SHUTDOWN_DELAY_SECONDS)
    from app.main import request_shutdown  # 延迟导入，避免与 app.main 形成循环依赖

    request_shutdown()


@router.post(
    "/shutdown",
    summary="停止后端服务",
    response_model=_SchemaResponse[None],
)
async def shutdown_backend(request: Request) -> _SchemaResponse[None]:
    """
    请求后端优雅退出（面板「停止服务」专用）

    只允许本机启动器直连调用；经 nginx 反代的请求视为外部访问并拒绝。
    """
    client_host = (request.client.host if request.client else "") or ""
    via_proxy = bool(
        request.headers.get("x-nginx-proxy")
        or request.headers.get("x-real-ip")
        or request.headers.get("x-forwarded-for")
    )
    if via_proxy or client_host not in _LOOPBACK_HOSTS:
        raise HTTPException(status_code=403, detail="仅允许本机服务管理控制台调用")

    asyncio.create_task(_delayed_shutdown())
    return _SchemaResponse(success=True)
