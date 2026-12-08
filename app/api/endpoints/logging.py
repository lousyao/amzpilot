"""运行时日志 API 端点（SSE 实时流 + 历史查询）。

对应前端「日志」面板：
- ``GET  /logging``          SSE 实时日志流（EventSource 订阅）
- ``GET  /logging/recent``   最近日志（JSON，便于首次加载）
- ``POST /logging/clear``     清空缓冲
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, Optional

from fastapi import APIRouter, Depends, Query

from app.api.response import Response as ApiResponse, ResponseAPIRouter
from fastapi.responses import StreamingResponse

from app.api.dependencies import get_current_user
from app.core.log_buffer import log_buffer

router = ResponseAPIRouter()


@router.get("/logging/recent")
def get_recent_logs(
    limit: int = Query(300, ge=1, le=2000),
    _: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """最近日志（JSON）。"""
    items = log_buffer.recent(limit)
    return {
        "items": [e.to_dict() for e in items],
        "count": len(items),
    }
@router.get("/logging")
def stream_logs(
    limit: int = Query(100, ge=0, le=2000),
    _: Dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """实时日志流（SSE）。

    前端用 ``new EventSource('/api/v1/logging')`` 订阅。
    连接后先回放最近 ``limit`` 条，再持续推送增量。

    注意：SSE 必须禁用缓冲，否则事件会被攒批 —— 经过反代时
    需 ``X-Accel-Buffering: no``（本项目反代已对该类型特殊处理）。
    """
    # 先回放
    backlog = log_buffer.recent(limit) if limit > 0 else []

    def event_generator() -> Iterator[str]:
        for entry in backlog:
            yield entry.to_sse()
        try:
            for entry in log_buffer.subscribe():
                yield entry.to_sse()
        except Exception:
            return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        }
    )


@router.post("/logging/clear")
def clear_logs(_: Dict[str, Any] = Depends(get_current_user)) -> ApiResponse:
    """清空日志缓冲。"""
    log_buffer.clear()
    return ApiResponse(success=True, message="日志已清空")