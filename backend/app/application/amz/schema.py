"""AmzPilot 轻量 schema 补丁。

现状：AMZ 相关表由 ``Base.metadata.create_all`` 建表，但已有库不会新增列，
而走势图需要 ``amz_snapshots`` 上的价格维度列。这里在启动时做一次幂等补列，
不引入 Alembic 迁移链（AMZ 表还没有历史 revision）。
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect, text

from app.db.engine import get_engine

logger = logging.getLogger(__name__)

# 表名 -> [(索引名, DDL)]
_AMZ_INDEXES: list[tuple[str, str]] = [
    # 探索页按大类取 asin、大类计数。必须把 asin 放进索引做成覆盖索引：
    # 只建 (site_id, level, category_name) 时每条命中都要回表取 asin，
    # 30 万条 level=0 关系在冷缓存下要 48 秒（实测）。
    (
        "amz_product_categories",
        "CREATE INDEX IF NOT EXISTS ix_amz_pc_level_name_asin "
        "ON amz_product_categories (site_id, level, category_name, asin)",
    ),
    # 高分好物 / 高性价比 / 探索按评分排序：rating 索引只有一列，第二排序键会落到临时 B 树。
    (
        "amz_products",
        "CREATE INDEX IF NOT EXISTS ix_amz_p_site_rating_reviews "
        "ON amz_products (site_id, rating DESC, reviews DESC)",
    ),
    # 潜力新品 / 探索按最新入库排序：first_seen 此前没有索引，34 万行全扫加排序要 10 秒以上。
    (
        "amz_products",
        "CREATE INDEX IF NOT EXISTS ix_amz_p_site_first_seen "
        "ON amz_products (site_id, first_seen DESC)",
    ),
    # 探索「价格从低到高/从高到低」：price 没有索引时同样全表排序。
    (
        "amz_products",
        "CREATE INDEX IF NOT EXISTS ix_amz_p_site_price ON amz_products (site_id, price)",
    ),
    # 详情页「相似产品 / 广告」按节点取同款：只按 (site_id, node_id) 前缀取 DISTINCT asin
    # 时每条命中都要回表，深层节点上万行要几十秒，覆盖索引后只读索引页。
    (
        "amz_product_categories",
        "CREATE INDEX IF NOT EXISTS ix_amz_pc_node_asin "
        "ON amz_product_categories (site_id, node_id, asin)",
    ),
]

# 早期版本建过的非覆盖索引：不删掉会被优化器选中，反而更慢
_AMZ_LEGACY_INDEXES: list[str] = ["ix_amz_pc_level_name"]

# 表名 -> {列名: DDL 类型}
_AMZ_COLUMNS: dict[str, dict[str, str]] = {
    "amz_snapshots": {
        "list_price": "FLOAT",
        "prime_price": "FLOAT",
        "coupon_text": "VARCHAR(255)",
        "coupon_price": "FLOAT",
    },
    "amz_sites": {
        # 采集开关：已有库补列时默认 1（开启），与历史上“启用即采集”的行为一致
        "collect_enabled": "BOOLEAN DEFAULT 1",
    },
}


def ensure_amz_columns() -> list[str]:
    """补齐 AMZ 表缺失列，返回实际新增的列名。"""
    engine = get_engine()
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    added: list[str] = []
    for table, columns in _AMZ_COLUMNS.items():
        if table not in tables:
            continue
        existing = {column["name"] for column in inspector.get_columns(table)}
        missing = {name: ddl for name, ddl in columns.items() if name not in existing}
        if not missing:
            continue
        with engine.begin() as conn:
            for name, ddl in missing.items():
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                added.append(f"{table}.{name}")
    if added:
        logger.info(f"[amz-schema] 补列完成：{', '.join(added)}")
    return added


def ensure_amz_indexes() -> list[str]:
    """补齐 AMZ 查询关键索引，返回本次实际新建的索引名。

    34 万商品 / 174 万类目关系下，缺这几个索引会让推荐与探索退化成全表排序：
    ``/discover/sources`` 实测 101 秒、``/discover`` 每页 911ms 起，
    冷缓存首次打开一个大类要 33 秒。全部 ``IF NOT EXISTS``，已存在时只是一次
    ``sqlite_master`` 查询，不会重复建。
    """
    engine = get_engine()
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    created: list[str] = []
    with engine.begin() as conn:
        existing = {row[0] for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'"))}
        # 先清掉不覆盖 asin 的旧索引，否则优化器会继续选它，回表取 asin 极慢
        for legacy in _AMZ_LEGACY_INDEXES:
            if legacy in existing:
                conn.execute(text(f"DROP INDEX IF EXISTS {legacy}"))
                logger.info(f"[amz-schema] 删除旧索引：{legacy}")
        for table, ddl in _AMZ_INDEXES:
            if table not in tables:
                continue
            name = ddl.split("INDEX IF NOT EXISTS ", 1)[1].split(" ON ", 1)[0].strip()
            if name in existing:
                continue
            conn.execute(text(ddl))
            created.append(name)
    if created:
        logger.info(f"[amz-schema] 补索引完成：{', '.join(created)}")
    return created
