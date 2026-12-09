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

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.collectors.category_tree import CategoryTreeCollector, TreeNode, collect_category_tree
from app.core.database import session_scope
from app.models import CategoryTreeNode, Product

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
    """后台启动采集。已在运行中返回 False。

    kwargs 透传给 CategoryTreeCollector（如 max_depth / max_nodes）。
    """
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


def _product_node_key(category_id: str) -> str:
    """把商品上的 category_id 映射到类目树节点 ID。

    商品的 category_id 形如 ``lawn-garden-361425011``（slug + 数字 node id），
    类目树的节点 ID 是纯数字（一级及以下）或 slug（顶层）。
    取最后一串数字作为节点 ID，没有数字就取第一段 slug。
    """
    if not category_id:
        return ""
    parts = [p for p in str(category_id).split("-") if p]
    for part in reversed(parts):
        if part.isdigit():
            return part
    return parts[0] if parts else ""


def _node_map(db: Session) -> Dict[str, CategoryTreeNode]:
    return {row.node_id: row for row in db.execute(select(CategoryTreeNode)).scalars()}


def _product_slug_key(category_id: str) -> str:
    """商品 category_id 的 slug 部分（顶层节点 ID）。

    ``lawn-garden-361425011`` → ``lawn-garden``；``kitchen`` → ``kitchen``。
    🔴 slug 自身含连字符（lawn-garden、cell-phones），只能剥掉结尾的数字段。
    """
    cid = str(category_id or "").strip()
    if not cid:
        return ""
    head, _, tail = cid.rpartition("-")
    if head and tail.isdigit():
        return head
    return cid


def _descendant_ids(db: Session, node_id: str) -> List[str]:
    """返回该节点及其全部后代的节点 ID。"""
    rows = list(db.execute(select(CategoryTreeNode)).scalars())
    children: Dict[str, List[str]] = {}
    for row in rows:
        if row.parent_id:
            children.setdefault(row.parent_id, []).append(row.node_id)
    out: List[str] = []
    queue = [node_id]
    seen = set()
    while queue:
        cur = queue.pop()
        if cur in seen:
            continue
        seen.add(cur)
        out.append(cur)
        queue.extend(children.get(cur, []))
    return out


def match_category_ids(db: Session, node_id: str) -> List[str]:
    """把「选中的类目节点」换成商品表里可匹配的 category_id 列表。

    🔴 为什么要在服务端换算：
       商品存的是 ``slug-nodeid``，菜单选中的是 nodeid；
       而且父类目要包含全部子类目的商品（亚马逊的层级就是这种语义）。

    🔴 为什么还要「前缀兜底」：
       类目树按层抓取，深层节点（如 ``lawn-garden-361425011``）可能还没被采到，
       但商品已经在库里了。只比节点 ID 会让用户点「Patio, Lawn & Garden」看到 0 条，
       所以顶层节点额外按 ``<slug>-`` 前缀匹配。
    """
    node = db.execute(
        select(CategoryTreeNode).where(CategoryTreeNode.node_id == node_id)
    ).scalar_one_or_none()
    keys = set(_descendant_ids(db, node_id))
    if not keys:
        return []

    # 顶层节点的 slug 就是商品 category_id 的第一段；子节点不能这样兜底，
    # 否则点某个子类目会把同级其它子类目的商品也算进来。
    slug = ""
    if node is not None and node.level == 0:
        slug = node.slug or node.node_id

    distinct = db.execute(select(Product.category_id).distinct()).scalars().all()
    out: List[str] = []
    for cid in distinct:
        if not cid:
            continue
        if _product_node_key(cid) in keys:
            out.append(cid)
        elif slug and str(cid).startswith(slug + "-"):
            out.append(cid)
    return out


def product_counts(db: Session) -> Dict[str, int]:
    """每个类目节点下的商品数（含子类目累加）。"""
    rows = list(db.execute(select(CategoryTreeNode)).scalars())
    parent_of = {row.node_id: row.parent_id for row in rows}
    distinct = [
        (cid, n)
        for cid, n in db.execute(
            select(Product.category_id, func.count(Product.id)).group_by(Product.category_id)
        ).all()
        if cid
    ]
    counts: Dict[str, int] = {}
    roots = {node_id for node_id, parent in parent_of.items() if not parent}
    for cid, n in distinct:
        key = _product_node_key(cid)
        if not key:
            continue
        # 商品挂在还没采到的深层节点上（如 lawn-garden-361425011）：
        # 归属到同 slug 的顶层节点，否则菜单上永远看不到这个数。
        # 🔴 注意 slug 自身可能带连字符（lawn-garden / cell-phones），
        #    不能按 split("-")[0] 取，要剥掉结尾那段数字。
        if key not in parent_of:
            head = _product_slug_key(cid)
            key = head if head in roots else ""
            if not key:
                continue
        cur: Optional[str] = key
        hops = 0
        while cur and hops < 10:
            counts[cur] = counts.get(cur, 0) + n
            cur = parent_of.get(cur)
            hops += 1
    return counts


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
    counts = product_counts(db)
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
            # 商品数按子树累加（父类目要带出子类目的商品）
            "product_count": counts.get(row.node_id, 0),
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
