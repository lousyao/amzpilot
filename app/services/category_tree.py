"""类目树服务：采集入库 + 树形查询。

数据源是亚马逊 zgbs 页面的 ``zg_bs_nav_*`` 链接（见 collectors/category_tree.py）。
采集是【全量替换】—— 每次成功采集后把新旧节点做 diff：
- 新增节点入库
- 已存在节点更新名称/父节点/排序/URL
- 本次未出现的节点不删（避免某次采集漏抓导致菜单内容丢失）

🔴 为什么不做全量删除重建：前端菜单正在被用户使用时，突然清空会导致
   浏览体验中断。类目树是慢变数据，保留历史节点更安全。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.collectors.category_tree import CategoryTreeCollector, TreeNode, collect_category_tree
from app.core.database import session_scope
from app.models import CategoryTreeNode

logger = logging.getLogger("amzpilot")

# 采集任务状态（进程内；重启后重置为 idle）
_state: Dict[str, Any] = {
    "running": False,
    "last_run": None,
    "last_stats": None,
    "error": None,
    "progress": [],
}


def status() -> Dict[str, Any]:
    """采集任务状态。"""
    return dict(_state, progress=list(_state["progress"]))


def _progress(message: str) -> None:
    _state["progress"].append(message)
    if len(_state["progress"]) > 100:
        _state["progress"] = _state["progress"][-100:]
    logger.info("[tree] %s", message)


def collect_async(force: bool = False, **kwargs: Any) -> bool:
    """后台启动采集。已在运行中返回 False。"""
    if _state["running"]:
        return False
    _state.update(
        running=True,
        error=None,
        progress=["开始采集亚马逊全站类目树..."],
    )

    def worker() -> None:
        try:
            nodes, stats = collect_category_tree(force=force, progress=_progress, **kwargs)
            saved = save_nodes(nodes)
            stats["saved"] = saved
            _state["last_stats"] = stats
            _state["last_run"] = datetime.now().isoformat()
            _progress("完成：采集 %d 节点，入库 %d" % (len(nodes), saved))
        except Exception as exc:  # noqa: BLE001
            logger.exception("[tree] 采集失败")
            _state["error"] = str(exc)
            _progress("失败：%s" % exc)
        finally:
            _state["running"] = False

    threading.Thread(target=worker, daemon=True, name="category-tree-collect").start()
    return True


def save_nodes(nodes: List[TreeNode]) -> int:
    """把采集到的节点写入数据库（upsert）。返回写入条数。"""
    saved = 0
    with session_scope() as db:
        existing = {
            row.node_id: row
            for row in db.execute(select(CategoryTreeNode)).scalars()
        }
        for node in nodes:
            row = existing.get(node.node_id)
            if row is None:
                row = CategoryTreeNode(node_id=node.node_id)
                db.add(row)
                saved += 1
            row.name = node.name
            row.parent_id = node.parent_id
            row.level = node.level
            row.sort = node.sort
            row.url = node.url
            row.slug = node.slug
            row.product_count = node.product_count
            row.updated_at = datetime.now()
        db.flush()
    return saved


def tree(db: Session, only_with_products: bool = False) -> List[Dict[str, Any]]:
    """读取类目树（嵌套结构）。

    Args:
        db: 数据库会话
        only_with_products: 只保留有商品的类目（浏览页用，避免空节点刷屏）
    """
    rows = list(db.execute(select(CategoryTreeNode)).scalars())
    if not rows:
        return []

    node_map: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        node_map[row.node_id] = {
            "id": row.node_id,
            "node_id": row.node_id,
            "name": row.name,
            "parent_id": row.parent_id,
            "level": row.level,
            "sort": row.sort,
            "url": row.url,
            "slug": row.slug,
            "product_count": row.product_count,
            "children": [],
        }

    roots: List[Dict[str, Any]] = []
    for item in node_map.values():
        parent = node_map.get(item["parent_id"] or "") if item["parent_id"] else None
        if parent is not None and parent is not item:
            parent["children"].append(item)
        else:
            roots.append(item)

    for item in node_map.values():
        item["children"].sort(key=lambda n: (n["sort"], n["name"]))

    def prune(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for n in nodes:
            kept_children = prune(n["children"])
            if (n["product_count"] or 0) > 0 or kept_children:
                n["children"] = kept_children
                out.append(n)
        return out

    roots.sort(key=lambda n: (n["sort"], n["name"]))
    return prune(roots) if only_with_products else roots


def flat_list(db: Session) -> List[Dict[str, Any]]:
    """平铺列表（供下拉框等使用）。"""
    rows = db.execute(
        select(CategoryTreeNode).order_by(CategoryTreeNode.level, CategoryTreeNode.name)
    ).scalars()
    return [
        {
            "id": r.node_id,
            "name": r.name,
            "level": r.level,
            "parent_id": r.parent_id,
            "url": r.url,
            "product_count": r.product_count,
        }
        for r in rows
    ]


def count(db: Session) -> int:
    return db.execute(select(CategoryTreeNode).count()).scalar_one()
