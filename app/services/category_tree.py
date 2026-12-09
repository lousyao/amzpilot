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

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.collectors.category_tree import CategoryTreeCollector, TreeNode, collect_category_tree
from app.core.database import session_scope
from app.core.shutdown import is_stopping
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
    """每个类目节点下的商品数（含子类目累加）。

    🔴 优先用 ``product_categories`` 关系表：写入时已把祖先链一起落库，
       按节点计数天然含子树，且不会因为「商品最后一次落在哪个类目」而错位。
    """
    from app.services import catalog as catalog_service

    counts = catalog_service.category_counts(db)
    if counts:
        return counts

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
            # 采集开关与优先级（前端菜单/采集类目页都要用）
            "enabled": bool(row.enabled),
            "prio": int(row.prio or 0),
            # 🔴 叶子判定：已展开过（确认没有下一层）且没有子节点。
            #    前端据此隐藏「+ 展开」按钮；未展开过的节点仍保留按钮。
            "expanded_at": row.expanded_at.isoformat() if row.expanded_at else None,
            "is_leaf": False,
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
        item["is_leaf"] = bool(item["expanded_at"]) and not item["children"]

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
            "enabled": bool(r.enabled),
            "prio": int(r.prio or 0),
        }
        for r in rows
    ]


# ---------------------------------------------------------------- 采集目标（树驱动）

def new_releases_url(row: CategoryTreeNode) -> str:
    """由类目树的 Best Sellers 链接推出同节点的 New Releases 链接。

    🔴 亚马逊两个榜单是同构 URL，只换路径前缀与 ref：
       /Best-Sellers-xxx/zgbs/<slug>/<node>
       → /gp/new-releases/<slug>/<node>/ref=zg_bsnr_nav_<slug>_<level>_<parent>
    """
    slug = row.slug or ""
    node = row.node_id
    parent = row.parent_id or ""
    if not slug or not node:
        return row.url
    # 🔴 顶层（level 0）的 node_id 就是 slug，亚马逊地址里没有再带一段 node：
    #    /gp/new-releases/electronics/ref=zg_bsnr_nav_electronics_0
    #    多写一段会 404，整条采集队列就抓不到东西。
    from app.services.sites import active_site

    base = active_site().base_url
    if node == slug:
        return (
            f"{base}/gp/new-releases/{slug}"
            f"/ref=zg_bsnr_nav_{slug}_0"
        )
    ref_parent = f"_{parent}" if parent else ""
    return (
        f"{base}/gp/new-releases/{slug}/{node}"
        f"/ref=zg_bsnr_nav_{slug}_{row.level}{ref_parent}"
    )


def collection_targets(
    db: Session,
    limit: Optional[int] = None,
    only_enabled: bool = True,
) -> List[Dict[str, Any]]:
    """本轮采集要抓的类目清单（从类目树派生，不再读用户手填的类目表）。

    🔴 用户要求（2026-12-09）：「默认采集全站子类目，不用设置 URL 和名称，
       只需要调整优先级、把某些类目跳过」。所以：
       - 采集目标 = 类目树里 enabled 的节点（默认全部启用）
       - 顺序 = prio 升序（越小越先）→ 同级再按 Amazon 原始顺序 → 名称
       - id 用 ``slug-node``（和商品表里存的 category_id 同一格式）
    """
    rows = list(db.execute(select(CategoryTreeNode)).scalars())
    if only_enabled:
        rows = [r for r in rows if r.enabled]

    # 🔴 2026-12-09 用户要求：只采「最底层」类目。
    #    ASIN 的真实排名挂在叶子类目上，采中间层会得到重复且不精确的排名。
    #    这里按「当前树里没有子节点」判定叶子：尚未展开的节点先按叶子处理，
    #    等它展开出子类目后自动降级为中间层，不再作为采集目标。
    all_rows = rows_all(db)
    parent_ids = {r.parent_id for r in all_rows if r.parent_id}
    rows = [r for r in rows if r.node_id not in parent_ids]
    if not rows:
        return []

    # 🔴 排序决定「全站什么时候能采完」：
    #    1) prio 越小越先（负值是用户手动置顶，一次性插队）；
    #    2) 没采过的先采，采过的按上次时间从旧到新轮转 ——
    #       否则每轮都抓同一批头部类目，全站永远铺不开。
    #    3) 子类目优先（顶层聚合页价值低）。
    from datetime import datetime as _dt

    rows.sort(
        key=lambda r: (
            int(r.prio or 0),
            0 if r.last_collected_at is None else 1,
            r.last_collected_at or _dt.min,
            0 if r.level > 0 else 1,
            int(r.sort or 0),
            r.name,
        )
    )
    counts = product_counts(db)
    by_id = {r.node_id: r for r in rows_all(db)}
    out: List[Dict[str, Any]] = []
    for r in rows:
        # 同名类目很多（Accessories 在手机/汽车/工具下各有一个），
        # 采集队列里要带父级名，否则用户没法区分。
        parent = by_id.get(r.parent_id or "")
        names: List[str] = []
        cur = parent
        hops = 0
        while cur is not None and hops < 5:
            names.insert(0, cur.name)
            cur = by_id.get(cur.parent_id or "")
            hops += 1
        out.append(
            {
                "id": f"{r.slug}-{r.node_id}" if r.slug and r.node_id.isdigit() else r.node_id,
                "node_id": r.node_id,
                "name": r.name,
                "parent_name": parent.name if parent else "",
                "path_names": names,
                "path": f"{r.slug}/{r.node_id}",
                "url": new_releases_url(r),
                "level": r.level,
                "prio": int(r.prio or 0),
                "enabled": bool(r.enabled),
                "last_collected_at": (
                    r.last_collected_at.isoformat() if r.last_collected_at else ""
                ),
                "product_count": counts.get(r.node_id, 0),
            }
        )
    return out[:limit] if limit else out


def rows_all(db: Session) -> List[CategoryTreeNode]:
    """全部节点（含被跳过的），供内部构造父级路径用。"""
    return list(db.execute(select(CategoryTreeNode)).scalars())


def set_enabled(db: Session, node_id: str, enabled: bool) -> Optional[CategoryTreeNode]:
    """标记某个类目「采集 / 跳过」。"""
    row = db.execute(
        select(CategoryTreeNode).where(CategoryTreeNode.node_id == node_id)
    ).scalar_one_or_none()
    if row is None:
        return None
    row.enabled = bool(enabled)
    row.updated_at = datetime.now()
    db.flush()
    return row


def mark_collected(db: Session, node_id: str, success: bool = True) -> None:
    """记录某类目刚被「处理」：更新 last_collected_at，成功时消耗一次性置顶。

    🔴 失败也要记时间（否则抓不动的类目会永远排在最前，每轮都浪费一个名额）。
       失败保留负优先级 → 用户置顶的类目仍会在下一轮优先重试。
    """
    row = db.execute(
        select(CategoryTreeNode).where(CategoryTreeNode.node_id == node_id)
    ).scalar_one_or_none()
    if row is None:
        return
    row.last_collected_at = datetime.now()
    if success and int(row.prio or 0) < 0:
        row.prio = 0
    row.updated_at = datetime.now()
    db.flush()


def set_enabled_batch(db: Session, node_ids: List[str], enabled: bool) -> int:
    """批量标记采集 / 跳过（含子树的整组操作）。"""
    ids = [str(i) for i in (node_ids or []) if i]
    if not ids:
        return 0
    rows = db.execute(
        select(CategoryTreeNode).where(CategoryTreeNode.node_id.in_(ids))
    ).scalars().all()
    for row in rows:
        row.enabled = bool(enabled)
        row.updated_at = datetime.now()
    db.flush()
    return len(rows)


def subtree_ids(db: Session, node_id: str) -> List[str]:
    """该节点 + 全部后代的 node_id（批量勾选整组用）。"""
    return _descendant_ids(db, node_id)


# ---------------------------------------------------------------- 按需展开子类目

def expand_children(db: Session, node_id: str) -> List[Dict[str, Any]]:
    """按需展开某个节点的子类目（用户点「展开」时才抓这一页）。

    🔴 为什么要懒加载：全站抓到第 4 层是几千个请求、几小时；
       而用户实际只会展开几条路径。点一层抓一层，几秒钟就能看到下一层。
    """
    import asyncio

    from app.collectors.category_tree import CategoryTreeCollector, TreeNode as CollectorNode

    row = db.execute(
        select(CategoryTreeNode).where(CategoryTreeNode.node_id == node_id)
    ).scalar_one_or_none()
    if row is None:
        raise LookupError(f"类目节点不存在：{node_id}")

    parent = CollectorNode(
        node_id=row.node_id,
        name=row.name,
        parent_id=row.parent_id,
        level=row.level,
        url=row.url,
        slug=row.slug or "",
    )

    collector = CategoryTreeCollector(max_depth=2, max_nodes=200)
    if not collector.runtime.ensure_browser():
        raise RuntimeError("浏览器不可用，无法展开子类目")

    page = collector._new_page()

    async def run() -> List[CollectorNode]:
        try:
            html = await collector._navigate(page, parent.url)
            children = collector._parse_children(html, parent)
            # 修正 level / parent（采集器按 parent.level+1 算，这里以库里为准）
            for i, child in enumerate(children):
                child.parent_id = parent.node_id
                child.level = parent.level + 1
                child.sort = i
            return children
        finally:
            try:
                await page.close()
            except Exception:  # noqa: BLE001
                pass

    children = collector.runtime.submit(run, timeout=240)
    saved = save_nodes(children)
    logger.info("[tree] 展开 %s 得到 %d 个子类目（新增 %d）", row.name, len(children), saved)
    return [
        {
            "id": c.node_id,
            "node_id": c.node_id,
            "name": c.name,
            "parent_id": c.parent_id,
            "level": c.level,
            "sort": c.sort,
            "url": c.url,
            "slug": c.slug,
            "product_count": 0,
            "enabled": True,
            "prio": 0,
            "children": [],
        }
        for c in children
    ]


def bump_priority(db: Session, node_id: str) -> Optional[CategoryTreeNode]:
    """把某个类目优先级置顶（并顺带打开采集开关）。"""
    row = db.execute(
        select(CategoryTreeNode).where(CategoryTreeNode.node_id == node_id)
    ).scalar_one_or_none()
    if row is None:
        return None
    lowest = db.execute(select(func.min(CategoryTreeNode.prio))).scalar_one()
    base = int(lowest or 0)
    row.prio = base - 1
    row.enabled = True
    row.updated_at = datetime.now()
    db.flush()
    return row


# ---------------------------------------------------------------- 深层展开（后台增量）
#
# 🔴 为什么不一次抓完整棵树：
#    亚马逊全站类目树是 2000~3000 节点，每节点一页、每页 10 秒起步，
#    一次抓完要 8 小时以上，中途必被风控；而且用户只需要「当前要看的
#    那条路径」先完整。
#    所以做成【增量任务】：每次只展开 limit 个「还没展开过」的节点，
#    从浅到深排队，随时可停、可续，进度落库（expanded_at）。

EXPAND_DEFAULT_MAX_DEPTH = 8
EXPAND_DEFAULT_LIMIT = 120
EXPAND_WAIT = (6.0, 11.0)  # 每页等待区间（秒）：比采集慢一点，避免触发验证码

_expand_state: Dict[str, Any] = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "total": 0,
    "done": 0,
    "added": 0,
    "current": "",
    "current_node": "",
    "errors": [],
    "last_error": None,
    "max_depth": EXPAND_DEFAULT_MAX_DEPTH,
    "eta_seconds": None,
    "progress": [],
}


def expand_status() -> Dict[str, Any]:
    """深层展开任务状态（含剩余待展开节点数）。"""
    out = dict(_expand_state)
    out["errors"] = list(_expand_state["errors"])[-20:]
    with session_scope() as db:
        out["pending"] = _pending_expand_count(db, int(out.get("max_depth") or EXPAND_DEFAULT_MAX_DEPTH))
        out["expanded"] = db.execute(
            select(func.count()).select_from(CategoryTreeNode).where(CategoryTreeNode.expanded_at.is_not(None))
        ).scalar_one()
        out["nodes"] = db.execute(select(func.count()).select_from(CategoryTreeNode)).scalar_one()
        out["max_level"] = db.execute(select(func.max(CategoryTreeNode.level))).scalar_one()
    return out


def _pending_expand_count(db: Session, max_depth: int) -> int:
    return db.execute(
        select(func.count())
        .select_from(CategoryTreeNode)
        .where(
            CategoryTreeNode.expanded_at.is_(None),
            CategoryTreeNode.level < max_depth,
        )
    ).scalar_one()


def _expand_node_url(row: CategoryTreeNode) -> str:
    """类目树的 Best Sellers 地址。

    库里有 url 用库里的；没有就按 ``/gp/bestsellers/<slug>/<node>`` 拼。
    顶层节点没有 node id（ID 就是 slug），用 ``/gp/bestsellers/<slug>``。
    """
    from app.collectors.category_tree import AMAZON_BASE

    if row.url:
        return row.url
    slug = row.slug or (row.node_id if row.level == 0 else "")
    if row.level == 0 or not row.node_id.isdigit():
        return f"{AMAZON_BASE}/gp/bestsellers/{slug}"
    return f"{AMAZON_BASE}/gp/bestsellers/{slug}/{row.node_id}"


def expand_deep_async(limit: int = EXPAND_DEFAULT_LIMIT, max_depth: int = EXPAND_DEFAULT_MAX_DEPTH) -> bool:
    """后台启动「深层类目展开」任务。已在运行返回 False。"""
    if _expand_state["running"]:
        return False
    _expand_state.update(
        running=True,
        started_at=datetime.now().isoformat(),
        finished_at=None,
        total=0,
        done=0,
        added=0,
        current="",
        current_node="",
        errors=[],
        last_error=None,
        max_depth=max_depth,
        eta_seconds=None,
        progress=[],
    )
    threading.Thread(
        target=_expand_worker,
        args=(max(1, limit), max(1, max_depth)),
        daemon=True,
        name="category-tree-expand",
    ).start()
    return True


def _expand_worker(limit: int, max_depth: int) -> None:
    import asyncio
    import random

    from app.collectors.category_tree import CategoryTreeCollector, TreeNode as CollectorNode
    from app.core.antiban import BudgetExceeded, guard

    try:
        with session_scope() as db:
            candidates = _expand_candidates(db, max_depth, limit)
        _expand_state["total"] = len(candidates)
        if not candidates:
            _ex_progress("没有需要展开的类目")
            return

        collector = CategoryTreeCollector(max_depth=max_depth, max_nodes=max(200, limit * 6))
        if not collector.runtime.ensure_browser():
            raise RuntimeError("浏览器不可用")
        page = collector._new_page()

        async def fetch_page(url: str) -> str:
            guard.check_budget()
            guard.consume(1)
            if guard.in_cooldown():
                raise RuntimeError("COOLDOWN")
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(random.uniform(*EXPAND_WAIT))
            html = await page.content()
            lowered = html.lower()
            if "captcha" in lowered or "robot check" in lowered or "automated access" in lowered:
                guard.trigger_cooldown("类目深层展开命中验证码")
                raise RuntimeError("CAPTCHA")
            return html

        from app.services import scheduler as _scheduler_mod

        scheduler_obj = getattr(_scheduler_mod, "scheduler", None)
        while not is_stopping():
            with session_scope() as db:
                row = _next_expand_node(db, max_depth)
            if row is None:
                break
            # 采集任务在跑时先让路：两个浏览器实例同时访问亚马逊最容易被风控
            while scheduler_obj is not None and scheduler_obj.is_running and not is_stopping():
                _expand_state["current"] = f"等待采集任务结束后继续（{row.name}）"
                _sleep(15)

            _expand_state["current"] = row.name
            _expand_state["current_node"] = row.node_id
            parent = CollectorNode(
                node_id=row.node_id,
                name=row.name,
                parent_id=row.parent_id,
                level=row.level,
                url=_expand_node_url(row),
                slug=row.slug or "",
            )
            url = parent.url

            try:
                async def task() -> List:
                    html = await fetch_page(url)
                    return collector._parse_children(html, parent)

                from app.core.page_lock import page_lock

                with page_lock:
                    children = collector.runtime.submit(task, timeout=300)
                for i, child in enumerate(children):
                    child.parent_id = row.node_id
                    child.level = row.level + 1
                    child.sort = i
                added = save_nodes(children) if children else 0
                with session_scope() as db:
                    db.execute(
                        update(CategoryTreeNode)
                        .where(CategoryTreeNode.node_id == row.node_id)
                        .values(expanded_at=datetime.now(), updated_at=datetime.now())
                    )
                _expand_state["added"] += added
                _expand_state["done"] += 1
                _ex_progress(
                    "%s → %d 个子类目（新增 %d，累计展开 %d/%d）"
                    % (row.name, len(children), added, _expand_state["done"], _expand_state["total"])
                )
            except BudgetExceeded as exc:
                _expand_state["last_error"] = str(exc)
                _ex_progress("预算用尽，任务暂停：%s" % exc)
                break
            except RuntimeError as exc:
                if "CAPTCHA" in str(exc) or "COOLDOWN" in str(exc):
                    _expand_state["last_error"] = "触发验证码，任务暂停"
                    _ex_progress("触发验证码/冷却，任务暂停")
                    break
                _record_expand_error(row, exc)
            except Exception as exc:  # noqa: BLE001
                _record_expand_error(row, exc)

            if _expand_state["total"]:
                avg = (datetime.now() - datetime.fromisoformat(_expand_state["started_at"])).total_seconds() / max(1, _expand_state["done"])
                left = _expand_state["total"] - _expand_state["done"]
                _expand_state["eta_seconds"] = int(avg * left)

            _sleep(random.uniform(4, 8))

        try:
            page.close()
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        logger.exception("[tree] 深层展开失败")
        _expand_state["last_error"] = str(exc)
        _ex_progress("失败：%s" % exc)
    finally:
        _expand_state["running"] = False
        _expand_state["current"] = ""
        _expand_state["finished_at"] = datetime.now().isoformat()


def _expand_candidates(db: Session, max_depth: int, limit: int) -> List[str]:
    """取一批待展开节点 ID：浅层优先 → 有商品的优先 → 名称稳定排序。"""
    rows = db.execute(
        select(CategoryTreeNode.node_id)
        .where(CategoryTreeNode.expanded_at.is_(None), CategoryTreeNode.level < max_depth)
        .order_by(
            CategoryTreeNode.level.asc(),
            CategoryTreeNode.product_count.desc().nullslast(),
            CategoryTreeNode.sort.asc(),
            CategoryTreeNode.name.asc(),
        )
        .limit(limit)
    ).scalars().all()
    return list(rows)


def _next_expand_node(db: Session, max_depth: int) -> Optional[CategoryTreeNode]:
    """每次只取一个：边展开边有新增节点，队列自然往深处走。"""
    ids = _expand_candidates(db, max_depth, 1)
    if not ids:
        return None
    return db.execute(
        select(CategoryTreeNode).where(CategoryTreeNode.node_id == ids[0])
    ).scalar_one_or_none()


def _record_expand_error(row: CategoryTreeNode, exc: Exception) -> None:
    msg = f"{row.name}: {exc}"
    _expand_state["errors"].append(msg)
    _expand_state["errors"] = _expand_state["errors"][-20:]
    logger.warning("[tree] 展开 %s 失败：%s", row.name, exc)
    _ex_progress("展开失败 %s：%s" % (row.name, exc))
    # 失败不标记 expanded_at → 下次任务会重试；连续失败过多的节点后续可人工跳过


def _sleep(seconds: float) -> None:
    import time

    for _ in range(int(max(1, seconds))):
        if is_stopping():
            return
        time.sleep(1)


def _ex_progress(message: str) -> None:
    _expand_state["progress"] = (_expand_state.get("progress") or [])[-99:] + [message]
    logger.info("[tree] %s", message)



def count(db: Session) -> int:
    return db.execute(select(CategoryTreeNode).count()).scalar_one()
