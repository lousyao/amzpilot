"""类目归属（商品 ↔ 亚马逊 node）业务层。

🔴 这里是「数据库识别商品」的唯一入口：
   - 商品以 ASIN 为业务主键（products.asin 唯一，关系表也用 asin 关联）；
   - 类目归属写在 ``product_categories``，一次采集一行，父子类目互不覆盖；
   - 写入时同步落祖先节点，父类目/顶层类目的查询不需要依赖完整的类目树。

   浏览商品、类目商品数、按类目的历史统计都从这里取数，
   不再直接读 ``products.category_id``（那是「最后一次采集」的快照，会覆盖）。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CategoryTreeNode, Product, ProductCategory

logger = logging.getLogger("amzpilot")

DEFAULT_SITE = "us"


def parse_category(category_id: str) -> tuple[str, str]:
    """把 ``slug-nodeid`` 拆成 ``(node_id, slug)``。

    顶层类目的 category_id 就是 slug（``lawn-garden``），此时 node == slug。
    """
    cid = str(category_id or "").strip()
    if not cid:
        return "", ""
    parts = [p for p in cid.split("-") if p]
    for part in reversed(parts):
        if part.isdigit():
            slug_ids = parts[: parts.index(part)]
            return part, "-".join(slug_ids)
    return cid, cid


def _tree_map(db: Session) -> Dict[str, CategoryTreeNode]:
    return {row.node_id: row for row in db.execute(select(CategoryTreeNode)).scalars()}


def node_path(db: Session, category_id: str) -> List[Dict[str, Any]]:
    """返回该 category_id 对应的「直接节点 + 祖先链」（直接节点在前）。

    🔴 直接节点永远是最末一级 node（如 361425011），即使它还没进类目树：
       这时用 ``category_name`` 造一条 level=-1 的行，不能拿顶层 slug 冒充它，
       否则商品会被算到父类目头上（这正是「错分类目」的来源）。
       祖先链查不到就退回同 slug 的顶层节点，保证父类目查询有数据。
    """
    node, slug = parse_category(category_id)
    if not node:
        return []
    rows = _tree_map(db)
    out: List[Dict[str, Any]] = []

    direct = rows.get(node)
    if direct is not None:
        out.append(
            {"node_id": direct.node_id, "name": direct.name, "level": direct.level, "slug": direct.slug}
        )
        cur: Optional[str] = direct.parent_id
        hops = 0
        while cur and cur in rows and hops < 8:
            row = rows[cur]
            out.append({"node_id": row.node_id, "name": row.name, "level": row.level, "slug": row.slug})
            cur = row.parent_id
            hops += 1
    else:
        # 还没采到的深层节点：直接节点用 -1 标记「层级未知」，祖先走 slug 顶层
        out.append({"node_id": node, "name": "", "level": -1, "slug": slug})
        root = rows.get(slug)
        if root is not None:
            out.append({"node_id": root.node_id, "name": root.name, "level": root.level, "slug": root.slug})
    return out


def link_product(
    db: Session,
    *,
    asin: str,
    category_id: str,
    category_name: str = "",
    site: str = DEFAULT_SITE,
    rank: Optional[int] = None,
) -> None:
    """把「某 ASIN 命中某类目」写入关系表（含祖先链）。

    同一个 ASIN 命中同一节点多次只累加 ``hit_count``，不会重复插行。
    """
    if not asin or not category_id:
        return
    node, slug = parse_category(category_id)
    if not node:
        return

    now = datetime.now()
    path = node_path(db, category_id)
    if not path:
        path = [{"node_id": node, "name": category_name or category_id, "level": -1, "slug": slug}]

    direct_node = node
    for item in path:
        is_direct = item["node_id"] == direct_node
        level = item["level"]
        if is_direct and level < 0:
            # 层级未知：挂到已知父级下一层，便于前端缩进展示
            parent = next((p for p in path if p["node_id"] != direct_node), None)
            level = (int(parent["level"]) + 1) if parent else 0
        name = item["name"] or (category_name if is_direct else "") or category_id
        row = db.execute(
            select(ProductCategory).where(
                ProductCategory.asin == asin,
                ProductCategory.node_id == item["node_id"],
                ProductCategory.site == site,
            )
        ).scalar_one_or_none()
        if row is None:
            row = ProductCategory(
                asin=asin,
                site=site,
                node_id=item["node_id"],
                category_id=category_id,
                category_name=name,
                slug=slug or item["slug"],
                level=level,
                is_direct=is_direct,
                rank=rank,
                hit_count=1,
                first_seen=now,
                last_seen=now,
            )
            db.add(row)
        else:
            row.hit_count = int(row.hit_count or 1) + 1
            row.last_seen = now
            if is_direct:
                row.is_direct = True
                row.category_id = category_id
                row.category_name = name or row.category_name
                row.rank = rank
                row.level = level
    db.flush()


def categories_for_asin(db: Session, asin: str, site: str = DEFAULT_SITE) -> List[Dict[str, Any]]:
    """该 ASIN 命中过的全部「直接类目」（带完整父级路径）。"""
    rows = list(
        db.execute(
            select(ProductCategory).where(
                ProductCategory.asin == asin,
                ProductCategory.site == site,
                ProductCategory.is_direct.is_(True),
            ).order_by(ProductCategory.rank.asc().nullslast())
        ).scalars()
    )
    tree = _tree_map(db)
    out: List[Dict[str, Any]] = []
    for row in rows:
        names: List[str] = []
        cur: Optional[str] = row.node_id
        hops = 0
        while cur and cur in tree and hops < 6:
            names.insert(0, tree[cur].name)
            cur = tree[cur].parent_id
            hops += 1
        if not names:
            # 节点还没进类目树：用同 slug 的顶层类目补出「父级 › 自身」
            root = tree.get(row.slug or "")
            names = [root.name] if root is not None else []
            names.append(row.category_name or row.category_id)
        out.append(
            {
                "node_id": row.node_id,
                "category_id": row.category_id,
                "name": row.category_name or names[-1],
                "path_names": names,
                "is_direct": True,
                "hit_count": int(row.hit_count or 1),
                "last_seen": row.last_seen,
            }
        )
    return out


def asins_in_node(db: Session, node_id: str, site: str = DEFAULT_SITE) -> List[str]:
    """该节点（含已落库的祖先汇总行）下的全部 ASIN。"""
    rows = db.execute(
        select(ProductCategory.asin).where(
            ProductCategory.node_id == str(node_id), ProductCategory.site == site
        )
    ).scalars().all()
    return sorted({a for a in rows if a})


def category_counts(db: Session, site: str = DEFAULT_SITE) -> Dict[str, int]:
    """每个节点下的商品数（关系表里已含祖先行，直接按节点计数）。"""
    rows = db.execute(
        select(ProductCategory.node_id, func.count(func.distinct(ProductCategory.asin))).where(
            ProductCategory.site == site
        ).group_by(ProductCategory.node_id)
    ).all()
    return {str(node): int(n) for node, n in rows if node}


def backfill(db: Session, site: str = DEFAULT_SITE) -> int:
    """把历史 ``products.category_id`` 迁进关系表。

    幂等：已有关系数据时不重复迁移；缺失的 ASIN 会补齐。
    用 ``products`` 里最后一次采集的类目做「直接节点」，
    再按类目树补祖先 —— 历史数据只能恢复到这个粒度。
    """
    products = list(
        db.execute(select(Product.asin, Product.category_id, Product.category_name)).all()
    )
    if not products:
        return 0
    existing = {
        (row.asin, row.node_id)
        for row in db.execute(
            select(ProductCategory.asin, ProductCategory.node_id).where(
                ProductCategory.site == site
            )
        ).all()
    }
    migrated = 0
    for asin, cid, cname in products:
        if not cid:
            continue
        node, _slug = parse_category(cid)
        if not node or (asin, node) in existing:
            continue
        # 🔴 清理错位的「直接行」：早期回填把顶层 slug 当成了直接节点，
        #    导致商品被算到父类目。删掉错的直接行，让祖先行保留。
        wrong_rows = list(
            db.execute(
                select(ProductCategory).where(
                    ProductCategory.asin == asin,
                    ProductCategory.site == site,
                    ProductCategory.is_direct.is_(True),
                    ProductCategory.node_id != node,
                )
            ).scalars()
        )
        for row in wrong_rows:
            db.delete(row)
        if wrong_rows:
            db.flush()
        link_product(db, asin=asin, category_id=cid, category_name=cname or "", site=site)
        migrated += 1
    if migrated:
        logger.info("[catalog] 回填类目归属 %d 个商品", migrated)
    return migrated
