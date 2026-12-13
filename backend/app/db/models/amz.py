"""
Amazon 站点、类目树、商品与采集运行记录 ORM。

这些表只保存 Amazon 业务数据，不改动 MoviePilot 原有媒体模型。
"""

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, get_id_column


class AmzSite(Base):
    """Amazon 站点（市场）配置。

    MP 的 PT 站点依赖 SitesHelper 资源与 PT 索引器协议，Amazon 没有对应协议。
    这里沿用 MP 站点配置的字段语义（名称/域名/优先级/Cookie/UA/代理/超时/启用）
    单独建表，避免把 Amazon 记录塞进 PT 站点目录后被认证和索引逻辑误判。
    """

    __tablename__ = "amz_sites"

    id = get_id_column()
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    marketplace: Mapped[str] = mapped_column(String(16), nullable=False)
    domain: Mapped[str] = mapped_column(String(128), nullable=False)
    base_url: Mapped[str] = mapped_column(String(255), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    language: Mapped[str] = mapped_column(String(16), default="en_US")
    zipcode: Mapped[Optional[str]] = mapped_column(String(16), default="10001")
    cookie: Mapped[Optional[str]] = mapped_column(Text)
    ua: Mapped[Optional[str]] = mapped_column(Text)
    proxy: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    timeout: Mapped[Optional[int]] = mapped_column(Integer, default=30)
    request_interval: Mapped[Optional[float]] = mapped_column(Float, default=2.0)
    pri: Mapped[Optional[int]] = mapped_column(Integer, default=0, index=True)
    is_active: Mapped[Optional[bool]] = mapped_column(Boolean, default=True, index=True)
    # 采集开关：与「启用」分开——站点可以启用（可选国家、可加商品库）但暂停后台采集。
    collect_enabled: Mapped[Optional[bool]] = mapped_column(Boolean, default=True, index=True)
    settings: Mapped[Optional[Any]] = mapped_column(JSON, default=dict)
    last_test_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_test_ok: Mapped[Optional[bool]] = mapped_column(Boolean)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    last_collect_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (
        UniqueConstraint("marketplace", name="uq_amz_site_marketplace"),
        Index("ix_amz_site_active_pri", "is_active", "pri"),
    )


class AmzCategory(Base):
    """Amazon 类目树节点。

    ``node_id`` 是亚马逊 URL 中的 node 数字，类目层级由
    ``ref=zg_bs_nav_<slug>_<level>_<parent>`` 还原。
    只有叶子节点参与商品采集；父节点由叶子商品的祖先关系补全查询。
    """

    __tablename__ = "amz_categories"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_node_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    level: Mapped[int] = mapped_column(Integer, default=0, index=True)
    slug: Mapped[str] = mapped_column(String(128), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    is_leaf: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_collect_enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=0, index=True)
    pinned_until: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    last_collected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    expanded_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    product_count: Mapped[Optional[int]] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (
        UniqueConstraint("site_id", "node_id", name="uq_amz_category_node"),
        Index("ix_amz_category_site_parent", "site_id", "parent_node_id"),
        Index("ix_amz_category_collect_order", "site_id", "is_leaf", "is_collect_enabled", "priority"),
    )


class AmzProduct(Base):
    """Amazon 商品主表，一个站点下一个 ASIN 一行，保存最新快照。"""

    __tablename__ = "amz_products"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    asin: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    image_url: Mapped[str] = mapped_column(Text, default="")
    product_url: Mapped[str] = mapped_column(Text, default="")
    brand: Mapped[str] = mapped_column(String(255), default="")
    category_name: Mapped[str] = mapped_column(String(255), default="")
    rank: Mapped[Optional[int]] = mapped_column(Integer)
    price: Mapped[Optional[float]] = mapped_column(Float)
    rating: Mapped[Optional[float]] = mapped_column(Float)
    reviews: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_root: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_root_name: Mapped[str] = mapped_column(String(255), default="")
    bsr_sub: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_sub_name: Mapped[str] = mapped_column(String(255), default="")
    sales_30d: Mapped[Optional[int]] = mapped_column(Integer)
    stock: Mapped[Optional[int]] = mapped_column(Integer)
    availability: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(32), default="active")
    detail_json: Mapped[str] = mapped_column(Text, default="")
    features_json: Mapped[str] = mapped_column(Text, default="")
    listed_days: Mapped[Optional[int]] = mapped_column(Integer)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        UniqueConstraint("site_id", "asin", name="uq_amz_product_site_asin"),
        Index("ix_amz_product_site_reviews", "site_id", "reviews"),
        Index("ix_amz_product_site_rating", "site_id", "rating"),
        Index("ix_amz_product_site_last_seen", "site_id", "last_seen"),
        # 以下三个给推荐分区与探索页排序用；DESC 排序靠 SQLite 反向扫描同一条索引。
        # 已有库由 app.application.amz.schema.ensure_amz_indexes 在启动时补齐。
        Index("ix_amz_p_site_rating_reviews", "site_id", "rating", "reviews"),
        Index("ix_amz_p_site_first_seen", "site_id", "first_seen"),
        Index("ix_amz_p_site_price", "site_id", "price"),
    )


class AmzProductCategory(Base):
    """商品与类目节点关系。

    一个 ASIN 可以出现在多个类目，因此不能只把类目写在商品主表。
    ``is_direct=1`` 表示榜单直接命中，``is_direct=0`` 表示祖先节点汇总。
    """

    __tablename__ = "amz_product_categories"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    asin: Mapped[str] = mapped_column(String(16), index=True)
    node_id: Mapped[str] = mapped_column(String(64), index=True)
    category_name: Mapped[str] = mapped_column(String(255), default="")
    level: Mapped[int] = mapped_column(Integer, default=0)
    is_direct: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    rank: Mapped[Optional[int]] = mapped_column(Integer)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        UniqueConstraint("site_id", "asin", "node_id", name="uq_amz_product_category"),
        Index("ix_amz_product_category_node", "site_id", "node_id"),
        # 详情卡片按「站点 + ASIN」取类目：没有它优化器会误选 is_direct 单列索引，
        # 在百万行表上退化成全表扫描（实测冷查询 24 秒）。
        Index("ix_amz_product_categories_site_asin", "site_id", "asin"),
        # 探索页按大类取 asin 与大类计数；已有库由 ensure_amz_indexes 启动时补齐。
        # asin 必须进索引，否则 DISTINCT asin 每条都要回表。
        Index("ix_amz_pc_level_name_asin", "site_id", "level", "category_name", "asin"),
    )


class AmzSnapshot(Base):
    """商品历史快照，用于排名、价格、评分、评价数的走势。"""

    __tablename__ = "amz_snapshots"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    asin: Mapped[str] = mapped_column(String(16), index=True)
    node_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    run_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    source: Mapped[str] = mapped_column(String(16), default="ranking", index=True)
    rank: Mapped[Optional[int]] = mapped_column(Integer)
    price: Mapped[Optional[float]] = mapped_column(Float)
    rating: Mapped[Optional[float]] = mapped_column(Float)
    reviews: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_root: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_root_name: Mapped[str] = mapped_column(String(255), default="")
    bsr_sub: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_sub_name: Mapped[str] = mapped_column(String(255), default="")
    sales_30d: Mapped[Optional[int]] = mapped_column(Integer)
    stock: Mapped[Optional[int]] = mapped_column(Integer)
    # 走势图价格维度：划列价、Prime 价、Coupon 原文与券后价
    list_price: Mapped[Optional[float]] = mapped_column(Float)
    prime_price: Mapped[Optional[float]] = mapped_column(Float)
    coupon_text: Mapped[str] = mapped_column(String(255), default="")
    coupon_price: Mapped[Optional[float]] = mapped_column(Float)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index("ix_amz_snapshot_site_asin_time", "site_id", "asin", "captured_at"),
        Index("ix_amz_snapshot_run", "run_id"),
        UniqueConstraint(
            "site_id",
            "asin",
            "node_id",
            "run_id",
            "source",
            name="uq_amz_snapshot_product_run",
        ),
    )


class AmzRun(Base):
    """一次 Amazon 采集运行记录。"""

    __tablename__ = "amz_runs"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(16), default="full")
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    categories_total: Mapped[int] = mapped_column(Integer, default=0)
    categories_ok: Mapped[int] = mapped_column(Integer, default=0)
    products_total: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    stats_json: Mapped[Optional[Any]] = mapped_column(JSON, default=dict)

    __table_args__ = (Index("ix_amz_run_site_time", "site_id", "started_at"),)


class AmzProductDetail(Base):
    """商品完整详情采集状态与解析结果。

    榜单只采到卡片字段，无法覆盖 A+、五点、详细描述和评论。详情页采集按
    ``site_id + asin`` 去重排队，同一 ASIN 被多个商品库引用时只抓一次；
    ``status`` 为 pending/ready/failed，worker 只消费 pending。
    """

    __tablename__ = "amz_product_details"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    asin: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    queue_source: Mapped[str] = mapped_column(String(16), default="manual", index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    brand: Mapped[str] = mapped_column(String(255), default="")
    image_url: Mapped[str] = mapped_column(Text, default="")
    product_url: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[Optional[float]] = mapped_column(Float)
    list_price: Mapped[Optional[float]] = mapped_column(Float)
    rating: Mapped[Optional[float]] = mapped_column(Float)
    reviews: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_root: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_root_name: Mapped[str] = mapped_column(String(255), default="")
    bsr_sub: Mapped[Optional[int]] = mapped_column(Integer)
    bsr_sub_name: Mapped[str] = mapped_column(String(255), default="")
    category_name: Mapped[str] = mapped_column(String(255), default="")
    category_path_json: Mapped[str] = mapped_column(Text, default="")
    bullets_json: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    aplus_html: Mapped[str] = mapped_column(Text, default="")
    aplus_blocks_json: Mapped[str] = mapped_column(Text, default="")
    reviews_json: Mapped[str] = mapped_column(Text, default="")
    reviews_status: Mapped[str] = mapped_column(String(32), default="")
    reviews_error: Mapped[str] = mapped_column(Text, default="")
    images_json: Mapped[str] = mapped_column(Text, default="")
    attributes_json: Mapped[str] = mapped_column(Text, default="")
    detail_json: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    queued_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    fetched_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    next_refresh_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (
        UniqueConstraint("site_id", "asin", name="uq_amz_product_detail_site_asin"),
        Index("ix_amz_product_detail_status_queue", "status", "queued_at"),
        Index("ix_amz_product_detail_site_fetched", "site_id", "fetched_at"),
    )


class AmzLibraryItem(Base):
    """商品库条目：选品库、自选库、竞品库共用一张表。

    ``library_kind`` 区分业务含义：
    - selection：选品库，后续由规则自动归纳；
    - watchlist：自选库，手动添加；
    - competitor：竞品库，手动添加。
    同一 ASIN 可以同时存在于多个库，因此唯一键包含 ``library_kind``。
    """

    __tablename__ = "amz_library_items"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    library_kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    asin: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    image_url: Mapped[str] = mapped_column(Text, default="")
    product_url: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[Optional[float]] = mapped_column(Float)
    rating: Mapped[Optional[float]] = mapped_column(Float)
    reviews: Mapped[Optional[int]] = mapped_column(Integer)
    category_name: Mapped[str] = mapped_column(String(255), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (
        UniqueConstraint("site_id", "library_kind", "asin", name="uq_amz_library_item"),
        Index("ix_amz_library_kind_time", "library_kind", "updated_at", "id"),
    )

class AmzSupplierOffer(Base):
    """1688 候选货源：一个 ASIN 可以挂多条报价（不同供应商 / 起订量）。

    只对选品库、自选库、竞品库三个库的商品采集，全站商品不进来。
    """

    __tablename__ = "amz_supplier_offers"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    asin: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    variant_asin: Mapped[Optional[str]] = mapped_column(String(16), index=True)
    source: Mapped[str] = mapped_column(String(16), default="1688", index=True)
    offer_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    offer_url: Mapped[str] = mapped_column(Text, default="")
    offer_title: Mapped[str] = mapped_column(Text, default="")
    offer_image: Mapped[str] = mapped_column(Text, default="")
    price_cny: Mapped[Optional[float]] = mapped_column(Float)
    price_tiers_json: Mapped[str] = mapped_column(Text, default="")
    moq: Mapped[Optional[int]] = mapped_column(Integer)
    freight_cny: Mapped[Optional[float]] = mapped_column(Float)
    shop_name: Mapped[str] = mapped_column(String(255), default="")
    match_type: Mapped[str] = mapped_column(String(16), default="image", index=True)
    match_score: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    rank_no: Mapped[Optional[int]] = mapped_column(Integer)
    raw_json: Mapped[str] = mapped_column(Text, default="")
    fetched_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (
        UniqueConstraint("site_id", "asin", "offer_id", name="uq_amz_supplier_offer"),
        Index("ix_amz_supplier_asin_time", "asin", "fetched_at", "id"),
    )


class AmzProductCost(Base):
    """商品成本主记录：一个 ASIN 只认一条「已确认」成本。"""

    __tablename__ = "amz_product_costs"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    asin: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    offer_id: Mapped[Optional[str]] = mapped_column(String(64))
    offer_url: Mapped[str] = mapped_column(Text, default="")
    offer_title: Mapped[str] = mapped_column(Text, default="")
    offer_image: Mapped[str] = mapped_column(Text, default="")
    cost_cny: Mapped[Optional[float]] = mapped_column(Float)
    qty: Mapped[int] = mapped_column(Integer, default=1)
    freight_cny: Mapped[Optional[float]] = mapped_column(Float)
    exchange_rate: Mapped[Optional[float]] = mapped_column(Float)
    cost_usd: Mapped[Optional[float]] = mapped_column(Float)
    fba_fee_usd: Mapped[Optional[float]] = mapped_column(Float)
    margin_rate: Mapped[Optional[float]] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    match_type: Mapped[str] = mapped_column(String(16), default="image")
    note: Mapped[str] = mapped_column(Text, default="")
    fetched_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (
        UniqueConstraint("site_id", "asin", name="uq_amz_product_cost"),
        Index("ix_amz_cost_status_time", "status", "updated_at", "id"),
    )


class AmzProductRevision(Base):
    """商品内容变更记录：标题 / 亮点 / 五点被改动时留痕，供详情卡时间轴展示。"""

    __tablename__ = "amz_product_revisions"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True, default=1)
    asin: Mapped[str] = mapped_column(String(16), index=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    changes_json: Mapped[str] = mapped_column(Text, default="[]")

    __table_args__ = (Index("ix_amz_revision_site_asin_time", "site_id", "asin", "captured_at"),)


class AmzCostSetting(Base):
    """成本管理全局配置：按站点存键值（海运费、汇率模式等）。"""

    __tablename__ = "amz_cost_settings"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True, default=1)
    key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (UniqueConstraint("site_id", "key", name="uq_amz_cost_setting"),)


class AmzFxRate(Base):
    """汇率缓存：一个币种一行，保留中国银行牌价原始字段。"""

    __tablename__ = "amz_fx_rates"

    id = get_id_column()
    code: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(32), default="")
    rate_to_cny: Mapped[Optional[float]] = mapped_column(Float)
    cash_buy: Mapped[Optional[float]] = mapped_column(Float)
    cash_sell: Mapped[Optional[float]] = mapped_column(Float)
    spot_buy: Mapped[Optional[float]] = mapped_column(Float)
    spot_sell: Mapped[Optional[float]] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(16), default="boc")
    published_at: Mapped[str] = mapped_column(String(32), default="")
    fetched_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (UniqueConstraint("code", name="uq_amz_fx_code"),)


class AmzCostExport(Base):
    """产品开发成本计算表：生成任务与 7 天下载历史。"""

    __tablename__ = "amz_cost_exports"

    id = get_id_column()
    site_id: Mapped[int] = mapped_column(Integer, index=True, default=1)
    file_name: Mapped[str] = mapped_column(String(255), default="")
    file_path: Mapped[str] = mapped_column(Text, default="")
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    asin_count: Mapped[int] = mapped_column(Integer, default=0)
    asins_json: Mapped[str] = mapped_column(Text, default="[]")
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)

    __table_args__ = (
        Index("ix_amz_cost_export_status_time", "status", "created_at", "id"),
        Index("ix_amz_cost_export_expires", "expires_at", "id"),
    )
