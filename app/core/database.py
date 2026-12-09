"""数据库层：SQLAlchemy 引擎与会话管理。

单机场景用 SQLite + WAL，足够支撑后台写入与 API 并发读。
SQLite 开启 WAL 后可支持「一个后台写线程 + 多个 API 读线程」并发。
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import DATA_DIR

DB_FILE = DATA_DIR / "amzpilot.db"
DB_URL = f"sqlite:///{DB_FILE.as_posix()}"


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


DATA_DIR.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    DB_URL,
    echo=False,
    future=True,
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _record) -> None:
    """SQLite 连接级 PRAGMA：WAL 提升并发，外键约束保证数据一致。"""
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    """建表（幂等）+ 轻量迁移（补齐新增列）。

    🔴 为什么需要迁移：
       ``create_all`` 只在表【不存在】时建表 —— 已存在的表不会因为
       模型加了新列而自动改结构。给老用户升级时新列会直接缺失，
       导致查询报 "no such column"。
       所以这里比对模型定义与实际表结构，把缺的列补上（ALTER TABLE ADD COLUMN）。
       只做「加列」，不改类型、不删列 —— 安全的向后兼容操作。
    """
    from app import models  # noqa: F401  确保模型已注册

    Base.metadata.create_all(bind=engine)
    _migrate_missing_columns()
    _normalize_priority()
    _backfill_product_categories()


def _normalize_priority() -> None:
    """清理旧版「负 prio 永久置顶」。

    🔴 旧逻辑点一次「优先」就把 prio 减 1，点得越多值越小，
       用户看到满屏「置顶」。新版置顶改用 ``pin_until``（3 天有效期），
       所以启动时把历史负值归零，只保留一次归一化。
    """
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE category_tree SET prio = 0, pin_until = NULL "
                "WHERE prio < 0"
            )
        )



def _backfill_product_categories() -> None:
    """把历史商品的类目归属迁进 ``product_categories``（幂等）。

    🔴 老库只有 ``products.category_id``（最后一次采集的类目），
       重建关系表后必须回填，否则浏览页按关系表过滤会一条都查不到。
    """
    import logging

    logger = logging.getLogger("amzpilot")
    try:
        from app.services import catalog

        with session_scope() as session:
            moved = catalog.backfill(session)
        if moved:
            logger.info("[db] 类目关系回填 %d 个商品", moved)
    except Exception as exc:  # noqa: BLE001 - 回填失败不能阻止启动
        logger.warning("[db] 类目关系回填失败：%s", exc)


def _migrate_missing_columns() -> None:
    """给已存在的表补齐模型里新增的列（ALTER TABLE ADD COLUMN）。"""
    import logging

    from sqlalchemy import inspect, text

    logger = logging.getLogger("amzpilot")
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        have = {c["name"] for c in inspector.get_columns(table.name)}
        for col in table.columns:
            if col.name in have:
                continue
            ddl = _column_ddl(col)
            if not ddl:
                continue
            try:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {ddl}"))
                logger.info(
                    "[db] 迁移：表 %s 新增列 %s", table.name, col.name
                )
            except Exception as exc:
                logger.warning(
                    "[db] 迁移失败：表 %s 列 %s — %s", table.name, col.name, exc
                )


def _column_ddl(col) -> str:
    """把列定义转成 ALTER TABLE 需要的 DDL 片段。

    🔴 SQLite 不允许「ADD COLUMN ... NOT NULL」而没有默认值：
       已有行拿不到值 → 直接报错 "Cannot add a NOT NULL column with
       default value NULL"。所以这里对没有 server_default 的
       NOT NULL 列补一个字面量默认值（空串 / 0）。
    """
    import sqlalchemy as sa

    try:
        type_text = col.type.compile(dialect=engine.dialect)
    except Exception:
        return ""

    parts = [f'"{col.name}"', type_text]

    default_sql = _server_default_sql(col)
    if default_sql:
        parts.append(f"DEFAULT {default_sql}")
        if not col.nullable:
            parts.append("NOT NULL")
    elif not col.nullable:
        # 🔴 SQLite 只允许加「有默认值的 NOT NULL 列」——
        #    否则报 "Cannot add a NOT NULL column with default value NULL"。
        parts.append("DEFAULT " + _empty_default(col))
        parts.append("NOT NULL")
    return " ".join(parts)


def _server_default_sql(col) -> str:
    """取列的服务端默认值 SQL（没有则空串）。"""
    default = getattr(col, "server_default", None)
    if default is None:
        return ""
    try:
        return str(default.arg.text)
    except Exception:
        try:
            return str(default.arg)
        except Exception:
            return ""


def _empty_default(col) -> str:
    """按列类型给出安全的空值字面量。"""
    import sqlalchemy as sa

    try:
        if isinstance(col.type, (sa.Integer, sa.BigInteger, sa.SmallInteger)):
            return "0"
        if isinstance(col.type, (sa.Float, sa.Numeric)):
            return "0"
        if isinstance(col.type, sa.Boolean):
            return "0"
    except Exception:
        pass
    return "''"


@contextmanager
def session_scope() -> Iterator[Session]:
    """事务上下文：正常结束提交，异常回滚。"""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI 依赖注入用。"""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
