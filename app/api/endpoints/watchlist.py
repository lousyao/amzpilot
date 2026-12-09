"""选品库 API 端点。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

from app.api.response import Response as ApiResponse, ResponseAPIRouter
from pydantic import BaseModel, Field

from app.services.watchlist import ALL_STATUSES, watchlist_service

router = ResponseAPIRouter()


class WatchAddRequest(BaseModel):
    """添加自选请求。"""

    asin: Optional[str] = Field(None, description="ASIN，可空")
    title: str = Field("", description="标题")
    source: str = Field("manual", description="来源：ranking/browser/manual")
    source_url: str = Field("", description="来源 URL")
    category_name: str = Field("", description="类目名")
    category_id: Optional[str] = Field(None, description="类目 ID")
    price: Optional[float] = Field(None, description="价格")
    rating: Optional[float] = Field(None, description="评分")
    image_url: str = Field("", description="主图")
    comment: str = Field("", description="备注")
    priority: int = Field(0, description="优先级，数字越小越优先")


class WatchUpdateRequest(BaseModel):
    """更新自选请求。"""

    title: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[int] = None
    comment: Optional[str] = None
    reject_reason: Optional[str] = None
    category_name: Optional[str] = None
    price: Optional[float] = None
    rating: Optional[float] = None


@router.get("/watchlist")
def get_watchlist(
    status: Optional[str] = Query(None, description="按状态过滤"),
    source: Optional[str] = Query(None, description="按来源过滤"),
    keyword: str = Query("", description="关键词（标题/ASIN/类目）"),
    limit: int = Query(200, ge=1, le=1000),
) -> List[Dict[str, Any]]:
    """选品库列表。"""
    if status and status not in ALL_STATUSES:
        raise HTTPException(status_code=400, detail=f"未知状态：{status}")
    items = watchlist_service.list(
        status=status, source=source, keyword=keyword, limit=limit
    )
    # 🔴 MP 契约：集合接口直接返回列表，前端用同一套解析逻辑；
    #    统计信息走响应头（X-Total-Count）而不是塞进 data。
    return [i.to_dict() for i in items]
@router.post("/watchlist")
def add_watch(payload: WatchAddRequest) -> Dict[str, Any]:
    """添加自选到选品库。"""
    result = watchlist_service.add(
        asin=payload.asin,
        title=payload.title,
        source=payload.source,
        source_url=payload.source_url,
        category_name=payload.category_name,
        category_id=payload.category_id,
        price=payload.price,
        rating=payload.rating,
        image_url=payload.image_url,
        comment=payload.comment,
        priority=payload.priority,
    )
    if not result["ok"]:
        raise HTTPException(status_code=409, detail=result["message"])
    return result.get("data")


@router.get("/watchlist/stats")
def get_stats() -> Dict[str, Any]:
    """各状态数量统计。

    🔴 必须排在 /watchlist/{item_id} 之前：否则 "stats" 会被当成 item_id 解析，
       前端拿不到统计（Path 参数校验直接 422）。
    """
    return watchlist_service.stats()


@router.get("/watchlist/{item_id}")
def get_watch(item_id: int) -> Dict[str, Any]:
    """单条自选详情。"""
    item = watchlist_service.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="条目不存在")
    return item.to_dict()


@router.put("/watchlist/{item_id}")
def update_watch(item_id: int, payload: WatchUpdateRequest) -> Dict[str, Any]:
    """更新自选（状态/优先级/备注等）。"""
    if payload.status and payload.status not in ALL_STATUSES:
        raise HTTPException(status_code=400, detail=f"未知状态：{payload.status}")
    result = watchlist_service.update(item_id, **payload.model_dump(exclude_none=True))
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["message"])
    return result.get("data")
@router.delete("/watchlist/{item_id}")
def remove_watch(item_id: int) -> ApiResponse:
    """删除自选。"""
    result = watchlist_service.remove(item_id)
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["message"])
    return ApiResponse(success=True, message=result["message"])
@router.post("/watchlist/clear-rejected")
def clear_rejected() -> ApiResponse:
    """清空已排除的条目。"""
    result = watchlist_service.clear_rejected()
    return ApiResponse(success=True, message=result["message"])