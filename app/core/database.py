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

DB_FILE = DATA_DIR / "amz_scout.db"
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
    """建表（幂等）。所有模型需先 import 才会注册到 metadata。"""
    from app import models  # noqa: F401  确保模型已注册

    Base.metadata.create_all(bind=engine)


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
