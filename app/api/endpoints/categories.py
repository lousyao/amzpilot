"""采集类目管理端点。"""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException

from app.api.response import Response as ApiResponse, ResponseAPIRouter
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import config
from app.core.database import get_db, session_scope
from app.schemas import CategoryCreate, CategoryOut
from app.services import category_tree as tree_service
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


# ---------- 亚马逊全站类目树 ----------

@router.get("/categories/tree")
def get_category_tree(
    only_with_products: bool = False,
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """亚马逊全站类目树（嵌套结构），供「浏览商品」左侧菜单使用。"""
    return tree_service.tree(db, only_with_products=only_with_products)


@router.get("/categories/tree/flat")
def get_category_tree_flat(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """类目树平铺列表（下拉框用）。"""
    return tree_service.flat_list(db)


@router.get("/categories/tree/status")
def get_category_tree_status() -> Dict[str, Any]:
    """类目树采集任务状态。"""
    return tree_service.status()


@router.post("/categories/tree/collect")
def collect_category_tree(
    depth: int = 8,
    force: bool = False,
) -> ApiResponse:
    """后台触发全站类目树采集（默认一直采到叶子，含 4 层以上）。

    Args:
        depth: 最大展开层级。默认 8，覆盖亚马逊最深路径；
               旧的「快速 / 标准」浅层采集已废弃。
        force: 是否重抓已入库节点。
    """
    started = tree_service.collect_async(force=force, max_depth=max(0, depth))
    if not started:
        raise HTTPException(status_code=409, detail="类目树采集正在进行中")
    return ApiResponse(success=True, message=f"类目树采集已启动（展开 {depth} 层）")


@router.get("/categories/tree/expand-status")
def get_expand_status() -> Dict[str, Any]:
    """深层类目展开任务状态：已展开多少、还剩多少、进度与预计时间。"""
    return tree_service.expand_status()


@router.post("/categories/tree/expand-deep")
def expand_deep_category_tree(limit: int = 120, max_depth: int = 8) -> ApiResponse:
    """后台增量展开类目树深层节点。

    Args:
        limit: 本次最多展开多少个「还没展开过」的节点（每节点约 10 秒）。
        max_depth: 展开到第几层（默认 8，覆盖亚马逊最深路径）。
    """
    started = tree_service.expand_deep_async(limit=limit, max_depth=max_depth)
    if not started:
        raise HTTPException(status_code=409, detail="深层展开任务正在进行中")
    return ApiResponse(
        success=True,
        message=f"深层展开已启动（本次最多 {limit} 个节点，深度 {max_depth}）",
    )


@router.get("/categories/tree/targets")
def get_collection_targets(
    limit: int = 200,
    include_disabled: bool = False,
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """采集队列（从类目树派生，按优先级排序）。

    前端「采集类目」页用它展示：谁先采、谁被跳过。

    Args:
        limit: 返回条数上限。
        include_disabled: true 时把「跳过」的类目也返回（展示用）。
    """
    targets = tree_service.collection_targets(db, limit=None, only_enabled=not include_disabled)
    return targets[: max(1, limit)]


@router.patch("/categories/tree/{node_id}/toggle")
def toggle_tree_node(node_id: str, enabled: bool = True, db: Session = Depends(get_db)) -> ApiResponse:
    """标记类目「采集 / 跳过」。"""
    row = tree_service.set_enabled(db, node_id, enabled)
    if row is None:
        raise HTTPException(status_code=404, detail=f"类目节点不存在：{node_id}")
    db.commit()
    return ApiResponse(
        success=True,
        message=f"{row.name} 已{'加入' if enabled else '跳过'}采集",
        data={"node_id": row.node_id, "enabled": bool(row.enabled), "prio": int(row.prio or 0)},
    )


@router.post("/categories/tree/{node_id}/priority")
def bump_tree_priority(node_id: str, db: Session = Depends(get_db)) -> ApiResponse:
    """把类目置顶 3 天（同时打开采集开关）。"""
    row = tree_service.bump_priority(db, node_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"类目节点不存在：{node_id}")
    db.commit()
    return ApiResponse(
        success=True,
        message=f"{row.name} 已置顶 3 天",
        data={
            "node_id": row.node_id,
            "enabled": bool(row.enabled),
            "prio": int(row.prio or 0),
            "pin_until": row.pin_until.isoformat() if row.pin_until else "",
        },
    )


@router.delete("/categories/tree/{node_id}/pin")
def clear_tree_pin(node_id: str, db: Session = Depends(get_db)) -> ApiResponse:
    """取消类目置顶。"""
    row = tree_service.clear_pin(db, node_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"类目节点不存在：{node_id}")
    db.commit()
    return ApiResponse(success=True, message=f"{row.name} 已取消置顶")


class TreeReorderRequest(BaseModel):
    """拖拽排序：按前端排好的顺序重写 prio。"""

    node_ids: List[str] = []


@router.post("/categories/tree/reorder")
def reorder_tree_targets(payload: TreeReorderRequest, db: Session = Depends(get_db)) -> ApiResponse:
    """手动拖拽排序后的队列顺序落库。"""
    changed = tree_service.reorder_targets(db, payload.node_ids)
    db.commit()
    return ApiResponse(success=True, message=f"已保存排序（{changed} 个类目调整）")


class TreeBatchRequest(BaseModel):
    """批量采集 / 跳过。"""

    node_ids: List[str] = []
    enabled: bool = True
    include_subtree: bool = False


@router.post("/categories/tree/batch")
def batch_toggle(payload: TreeBatchRequest, db: Session = Depends(get_db)) -> ApiResponse:
    """批量设置采集 / 跳过（可带子树）。

    前端「配置采集/跳过」页的整组勾选、整类目跳过都走这里。
    """
    ids: List[str] = []
    for nid in payload.node_ids:
        ids.append(nid)
        if payload.include_subtree:
            ids.extend(tree_service.subtree_ids(db, nid))
    changed = tree_service.set_enabled_batch(db, ids, payload.enabled)
    db.commit()
    return ApiResponse(
        success=True,
        message=f"已{'采集' if payload.enabled else '跳过'} {changed} 个类目",
        data={"changed": changed},
    )


@router.get("/categories/tree/{node_id}/children")
def expand_node_children(node_id: str, db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """按需展开某节点的下一层子类目（现场抓这一页，几秒）。"""
    try:
        return tree_service.expand_children(db, node_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"展开失败：{exc}") from exc
