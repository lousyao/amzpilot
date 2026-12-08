"""站点管理 API 端点。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.sites import (
    build_url,
    get_site,
    list_sites_with_settings,
    parse_site_from_url,
    update_site,
)

router = APIRouter()


class SiteUpdateRequest(BaseModel):
    """站点设置更新请求。"""

    enabled: Optional[bool] = None
    pri: Optional[int] = None
    name: Optional[str] = None


@router.get("/sites")
def get_sites() -> Dict[str, Any]:
    """站点列表（含启用状态与优先级）。"""
    return {"success": True, "data": list_sites_with_settings()}


@router.get("/sites/{key}")
def get_site_detail(key: str) -> Dict[str, Any]:
    """单个站点详情。"""
    site = get_site(key)
    if site is None:
        raise HTTPException(status_code=404, detail=f"未知站点：{key}")
    return {"success": True, "data": site.to_dict()}


@router.put("/sites/{key}")
def update_site_setting(key: str, payload: SiteUpdateRequest) -> Dict[str, Any]:
    """更新站点设置（启用/优先级/名称）。"""
    result = update_site(key, **payload.model_dump(exclude_none=True))
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["message"])
    return {"success": True, "message": result["message"], "data": result.get("data")}


@router.get("/sites/resolve/url")
def resolve_site(url: str) -> Dict[str, Any]:
    """从 URL 反查所属站点。"""
    site = parse_site_from_url(url)
    if site is None:
        return {"success": True, "data": None, "message": "未识别出亚马逊站点"}
    return {"success": True, "data": site.to_dict()}


@router.get("/sites/{key}/url")
def build_site_url(key: str, path: str = "/") -> Dict[str, Any]:
    """按站点拼 URL。"""
    site = get_site(key)
    if site is None:
        raise HTTPException(status_code=404, detail=f"未知站点：{key}")
    return {"success": True, "data": {"url": build_url(key, path)}}
