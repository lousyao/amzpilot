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


class CategoryTreeNode(Base):
    """亚马逊全站类目树节点（复刻站点类目菜单的数据源）。

    🔴 与 ``Category`` 的区别：
       ``Category`` 是【用户配置的采集目标】（New Releases 榜单子类目）；
       本表是【采集来的亚马逊站点类目树】，供前端「浏览商品」的类目菜单使用。
       两者职责不同，不能混在一张表里。

    节点 ID 用亚马逊的 ``node=<id>``（URL 里的数字），如 289913 = Small Appliances。
    层级与父子关系来自 ``ref=zg_bs_nav_<类目>_<层级>_<父node>``。
    """

    __tablename__ = "category_tree"

    node_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    parent_id: Mapped[Optional[str]] = mapped_column(String(64), default=None, index=True)
    level: Mapped[int] = mapped_column(Integer, default=0)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    url: Mapped[str] = mapped_column(String(512), default="")
    slug: Mapped[str] = mapped_column(String(128), default="")
    product_count: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    # 采集开关与优先级（2026-12-09 新增）
    # 🔴 采集目标不再是用户手填的类目表，而是这张树：enabled=是否采这个类目，
    #    prio 越小越先采（「优先采集」把值减到当前最小值以下 → 置顶）。
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    prio: Mapped[int] = mapped_column(Integer, default=0, index=True)
    # 手动置顶的有效期。用户点「优先采集」只置顶 3 天，到期自动失效；
    # 🔴 不直接改 prio，避免一次置顶永久插队（旧的负 prio 逻辑已废弃）。
    pin_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 上次真正抓过这个类目的时间：采集队列靠它轮转，避免每轮都从头抓同样的类目
    last_collected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 该类目是否已经向下展开过一层（空值 = 还没抓过子类目）。
    # 🔴 类目树全站有几千节点，不能一次抓完：后台任务按这个字段增量展开，
    #    抓到 0 个子类目也算「展开过」（叶子节点），避免反复回访。
    expanded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Product(Base):
    """商品主表：保存该 ASIN 最新一次抓到的字段。"""

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asin: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    # 站点（市场）：us / uk / de ...，第一个适配的是美国站
    site: Mapped[str] = mapped_column(String(8), default="us", index=True)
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
    # 亚马逊商品页 BSR 是「大类 + 子类」两行，例如：
    #   #2,809 in Sports & Outdoors（大类）
    #   #22 in Camping Coolers（子类）
    # bsr 保留为首次/主排名（兼容旧逻辑），下面四个字段分开存，供类目排名分析。
    bsr_root: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    bsr_root_name: Mapped[str] = mapped_column(String(255), default="")
    bsr_sub: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    bsr_sub_name: Mapped[str] = mapped_column(String(255), default="")
    street_date: Mapped[Optional[str]] = mapped_column(String(32), default="")
    listed_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    seller: Mapped[str] = mapped_column(String(255), default="")
    variants: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    organic_terms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # ---- 浏览商品时采集的实时字段（2026-12-08 新增）----
    # 🔴 这些字段来自「浏览商品」页的详情页抽取，是入库供后期统计用的原始数据。
    #    销量等历史指标不存这里，而是从 snapshots 序列算出来。
    list_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    availability: Mapped[str] = mapped_column(String(255), default="")
    stock: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # -1=有货未知数量 0=无货
    merchant: Mapped[str] = mapped_column(String(255), default="")
    date_first_available: Mapped[str] = mapped_column(String(64), default="")
    features_json: Mapped[str] = mapped_column(Text, default="")   # JSON：卖点
    detail_json: Mapped[str] = mapped_column(Text, default="")      # JSON：详情表

    # ---- FBA 成本计算字段（2026-12-09 新增）----
    # 🔴 FBA 按【包装尺寸】计费，不是本体尺寸 —— 这些字段来自详情页的 Package Dimensions。
    package_length_in: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    package_width_in: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    package_height_in: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    package_weight_lb: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    purchase_cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # 采购价（1688 匹配）
    freight_cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)   # 头程分摊

    # 最近一次「浏览商品」采集到该商品的时间（与榜单采集区分）
    browsed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True, index=True
    )
    # 最近一次详情页补采尝试（无论成功失败），避免失败商品每轮重试占额度
    detail_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)

    # 运营状态：new=首次发现 shortlisted=已优选 rejected=已排除
    status: Mapped[str] = mapped_column(String(32), default="new", index=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")

    first_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

    category: Mapped[Optional[Category]] = relationship(back_populates="products")
    snapshots: Mapped[list["Snapshot"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class ProductCategory(Base):
    """商品 ↔ 亚马逊类目节点的关系表（一个 ASIN 可属多个类目）。

    🔴 为什么必须单独建表：
       ``products.category_id`` 只能存「最后一次采集落在哪个类目」——
       同一个 ASIN 同时出现在父类目和子类目榜单里时，后写的会覆盖先写的，
       浏览页就会出现「点 A 类目看到 B 类目的商品」「点子类目 0 条、
       点父类目一堆」的错分类现象。
       关系表以 ASIN 为业务主键，保留每一次采集命中的节点，互不覆盖。

    🔴 为什么同时写祖先节点（``is_direct=0``）：
       亚马逊类目树只采到部分层级（如 Picnic Baskets 这类深层节点还没进树），
       只记最末节点会让父类目/顶层类目查不到商品。
       写入时把祖先链一起落库，任意层级查询都是「node_id 等值」，不用猜。
    """

    __tablename__ = "product_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asin: Mapped[str] = mapped_column(String(16), index=True)
    site: Mapped[str] = mapped_column(String(8), default="us", index=True)
    # 亚马逊 node id（顶层节点就是 slug，如 lawn-garden）
    node_id: Mapped[str] = mapped_column(String(64), index=True)
    # 兼容旧字段：slug-nodeid（如 lawn-garden-361425011）
    category_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    category_name: Mapped[str] = mapped_column(String(255), default="")
    slug: Mapped[str] = mapped_column(String(128), default="")
    level: Mapped[int] = mapped_column(Integer, default=0)
    # 1 = 本次采集命中的真实节点；0 = 祖先链上的汇总节点
    is_direct: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    rank: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    hit_count: Mapped[int] = mapped_column(Integer, default=1)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        UniqueConstraint("asin", "node_id", "site", name="uq_product_category"),
        Index("ix_product_category_node", "node_id", "site"),
    )


class Snapshot(Base):
    """抓取快照：某 ASIN 在某次抓取时的状态。

    🔴 ``source`` 区分数据来源（2026-12-08）：
       - ``ranking``：后台榜单采集（New Releases 定时抓取）
       - ``browser``：用户在「浏览商品」页浏览时顺手采集
       - ``manual`` ：手工添加

       两类快照合成同一条单品历史序列 —— 销量趋势、价格走势、
       上榜频次都基于它计算（类似卖家精灵的日 K 线思路）。
    """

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
    # 该次快照命中的亚马逊类目节点（纯 node id，用于按类目算历史）
    category_node: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    site: Mapped[str] = mapped_column(String(8), default="us", index=True)
    # 数据来源：ranking / browser / manual
    source: Mapped[str] = mapped_column(String(32), default="ranking", index=True)
    rank: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # 商品页 BSR（大类/子类）也随快照留痕，K 线可切换「大类排名 / 子类排名」
    bsr_root: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    bsr_root_name: Mapped[str] = mapped_column(String(255), default="")
    bsr_sub: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    bsr_sub_name: Mapped[str] = mapped_column(String(255), default="")
    price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    rating: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    reviews: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    sales_30d: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # 库存（-1=有货未知数量 / 0=无货），浏览采集才有
    stock: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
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


class WatchItem(Base):
    """选品库条目（用户自选）。

    设计参考成熟项目的「订阅」模型 —— 核心是「可追踪 + 有状态 + 有来源」：
    - 每个条目是一个待跟进的选品目标（来自榜单、浏览器、或手动添加）
    - ``status`` 记录它走到哪一步了（新建 → 跟踪中 → 已入库 / 已排除）
    - ``source_url`` + ``source`` 记录它从哪来，便于回溯与二次分析
    """

    __tablename__ = "watch_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # ASIN（手动添加时可能为空）
    asin: Mapped[Optional[str]] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    # 来源：ranking（榜单）/ browser（浏览器）/ manual（手动）
    source: Mapped[str] = mapped_column(String(32), default="manual", index=True)
    source_url: Mapped[str] = mapped_column(Text, default="")
    category_name: Mapped[str] = mapped_column(String(255), default="")
    category_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # 状态：new 新建 / tracking 跟踪中 / shortlisted 已入选 / rejected 已排除
    status: Mapped[str] = mapped_column(String(32), default="new", index=True)
    # 优先级（数字越小越优先），参考订阅模型的优先级机制
    priority: Mapped[int] = mapped_column(Integer, default=0, index=True)
    # 抓取时的价格与评分，作为跟进时的基线
    price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    rating: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    image_url: Mapped[str] = mapped_column(Text, default="")
    # 用户备注
    comment: Mapped[str] = mapped_column(Text, default="")
    # 排除原因（status=rejected 时有值）
    reject_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (Index("ix_watch_asin_status", "asin", "status"),)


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
