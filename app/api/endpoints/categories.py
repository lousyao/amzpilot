"""采集类目管理端点。"""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException

from app.api.response import Response as ApiResponse, ResponseAPIRouter
from sqlalchemy.orm import Session

from app.core.config import config
from app.core.database import get_db, session_scope
from app.schemas import CategoryCreate, CategoryOut
from app.services import scout

router = ResponseAPIRouter()


@router.get("/categories", response_model=List[CategoryOut])
def list_categories(db: Session = Depends(get_db)) -> List[CategoryOut]:
    """列出采集类目。"""
    scout.sync_categories(db)
    from sqlalchemy import select

    from app.models import Category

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
def add_category(payload: CategoryCreate) -> ApiResponse:
    """新增采集类目。"""
    cats = config.get("categories", default=[]) or []
    if any(c.get("id") == payload.id for c in cats):
        raise HTTPException(status_code=409, detail="类目已存在")
    cats.append(payload.model_dump())
    config.replace_section("categories", cats)
    with session_scope() as session:
        scout.sync_categories(session)
    return ApiResponse(success=True, message=f"已添加类目 {payload.name or payload.id}")


@router.delete("/categories/{category_id}")
def delete_category(category_id: str) -> ApiResponse:
    """删除采集类目。"""
    cats = config.get("categories", default=[]) or []
    new_cats = [c for c in cats if c.get("id") != category_id]
    if len(new_cats) == len(cats):
        raise HTTPException(status_code=404, detail="类目不存在")
    config.replace_section("categories", new_cats)
    with session_scope() as session:
        scout.sync_categories(session)
    return ApiResponse(success=True, message="已删除类目")
@router.patch("/categories/{category_id}/toggle")
def toggle_category(category_id: str) -> ApiResponse:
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
    return ApiResponse(success=True, message="已更新类目状态")