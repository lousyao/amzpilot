"""ORM 数据模型。

表设计：
- ``categories``    采集的类目（New Releases 子类）
- ``products``      商品主表，每个 ASIN 一行，保存最新快照字段
- ``snapshots``     每次抓取的榜单快照（商品 + 排名 + 价格 + 销量），用于走势分析
- ``runs``          采集任务运行记录，用于可观测性
- ``selections``    规则优选结果，记录每次优选命中的商品与得分构成

为什么把 snapshots 与 products 分开：
products 存「当前状态」便于列表查询；snapshots 存「历史序列」用于算排名趋势、
上榜次数、销量增速。两者分离后，列表页不必扫描历史表。
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Category(Base):
    """New Releases 榜单类目。"""

    __tablename__ = "categories"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    path: Mapped[str] = mapped_column(String(255), default="")
    url: Mapped[str] = mapped_column(String(512), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    products: Mapped[list["Product"]] = relationship(back_populates="category")
    snapshots: Mapped[list["Snapshot"]] = relationship(back_populates="category")


class Product(Base):
    """商品主表：保存该 ASIN 最新一次抓到的字段。"""

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asin: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    brand: Mapped[str] = mapped_column(String(128), default="")
    image_url: Mapped[str] = mapped_column(Text, default="")
    product_url: Mapped[str] = mapped_column(Text, default="")
    category_id: Mapped[Optional[str]] = mapped_column(
        String(128), ForeignKey("categories.id", ondelete="SET NULL"), nullable=True
    )
    category_name: Mapped[str] = mapped_column(String(255), default="")

    # 榜单与价格
    rank: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    rating: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    reviews: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # 卖家精灵面板扩展字段
    sales_30d: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    sales_30d_child: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    revenue_30d: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    fba_fee: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    bsr: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    street_date: Mapped[Optional[str]] = mapped_column(String(32), default="")
    listed_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    seller: Mapped[str] = mapped_column(String(255), default="")
    variants: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    organic_terms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # 运营状态：new=首次发现 shortlisted=已优选 rejected=已排除
    status: Mapped[str] = mapped_column(String(32), default="new", index=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

    category: Mapped[Optional[Category]] = relationship(back_populates="products")
    snapshots: Mapped[list["Snapshot"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class Snapshot(Base):
    """抓取快照：某 ASIN 在某次抓取时的榜单状态。"""

    __tablename__ = "snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asin: Mapped[str] = mapped_column(String(16), index=True)
    category_id: Mapped[Optional[str]] = mapped_column(
        String(128), ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    product_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=True, index=True
    )
    run_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    rank: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    rating: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    reviews: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    sales_30d: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

    product: Mapped[Optional[Product]] = relationship(back_populates="snapshots")
    category: Mapped[Optional[Category]] = relationship(back_populates="snapshots")

    __table_args__ = (
        UniqueConstraint("asin", "run_id", name="uq_snapshot_asin_run"),
        Index("ix_snapshot_asin_captured", "asin", "captured_at"),
    )


class Run(Base):
    """采集任务运行记录。"""

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="running")  # running/success/failed/skipped
    trigger: Mapped[str] = mapped_column(String(32), default="schedule")  # schedule/manual
    categories_total: Mapped[int] = mapped_column(Integer, default=0)
    categories_ok: Mapped[int] = mapped_column(Integer, default=0)
    items_total: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    stats_json: Mapped[str] = mapped_column(Text, default="")


class User(Base):
    """本地用户。

    字段命名与主流做法保持一致（用户名 / 加密密码 / 启用状态 / 超级管理员 /
    头像 / 权限 / 个性化设置），便于后续扩展多用户与权限分级。
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(255), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False)
    avatar: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # 权限（JSON）与个性化设置（JSON）
    permissions: Mapped[dict] = mapped_column(JSON, default=dict)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    # 是否仍在使用初始密码（首次登录后应提示修改）
    is_default_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    password_changed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Selection(Base):
    """规则优选结果快照：某次优选命中的商品与得分明细。"""

    __tablename__ = "selections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asin: Mapped[str] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    category_name: Mapped[str] = mapped_column(String(255), default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    score_detail: Mapped[str] = mapped_column(Text, default="")  # JSON：各维度得分
    rank: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sales_30d: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    trend: Mapped[str] = mapped_column(String(32), default="")  # rising/stable/falling/new
    rules_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

    __table_args__ = (Index("ix_selection_created_score", "created_at", "score"),)
