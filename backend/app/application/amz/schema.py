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
