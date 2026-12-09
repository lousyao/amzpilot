"""Pydantic 数据模型（API 出入参）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class CategoryOut(BaseModel):
    """类目输出。"""

    id: str
    name: str
    path: str
    url: str
    enabled: bool
    last_fetched_at: Optional[datetime] = None


class CategoryCreate(BaseModel):
    """新增类目请求。"""

    id: str = Field(..., description="类目唯一标识，如 lawn-garden-361425011")
    name: str = Field("", description="类目显示名")
    path: str = Field("", description="URL 路径片段，如 lawn-garden/361425011")
    url: str = Field(..., description="完整 New Releases 榜单 URL")
    enabled: bool = True


class ProductOut(BaseModel):
    """商品输出：主图 + 销量 + 单价 + 基础信息。"""

    asin: str
    title: str
    brand: str = ""
    image_url: str = ""
    product_url: str = ""
    category_id: Optional[str] = None
    category_name: str = ""
    rank: Optional[int] = None
    price: Optional[float] = None
    rating: Optional[float] = None
    reviews: Optional[int] = None
    sales_30d: Optional[int] = None
    sales_30d_child: Optional[int] = None
    revenue_30d: Optional[float] = None
    fba_fee: Optional[float] = None
    bsr: Optional[int] = None
    bsr_root: Optional[int] = None
    bsr_root_name: str = ""
    bsr_sub: Optional[int] = None
    bsr_sub_name: str = ""
    street_date: Optional[str] = ""
    listed_days: Optional[int] = None
    seller: str = ""
    variants: Optional[int] = None
    organic_terms: Optional[int] = None
    status: str = "new"
    first_seen: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    # ---- 浏览商品采集的实时字段（2026-12-08 新增）----
    list_price: Optional[float] = None
    availability: str = ""
    stock: Optional[int] = None
    merchant: str = ""
    date_first_available: str = ""
    browsed_at: Optional[datetime] = None
    detail_at: Optional[datetime] = None
    package_length_in: Optional[float] = None
    package_width_in: Optional[float] = None
    package_height_in: Optional[float] = None
    package_weight_lb: Optional[float] = None
    # ---- 数据库历史派生的指标（2026-12-08 新增）----
    # 🔴 销量展示来自数据库历史序列，不是单次抓取值：
    #    est_sales_30d 为估算值（插件缺失时按评论增速反推），
    #    sales_source 标明来源（plugin / estimated / none）。
    est_sales_30d: Optional[int] = None
    sales_source: str = "none"
    daily_growth: Optional[float] = None
    review_delta: int = 0
    appearances: int = 0
    # 该 ASIN 命中的类目节点（含父级路径），来自 product_categories
    categories: List[Dict[str, Any]] = []
    stock_delta: int = 0
    # 优选结果字段
    score: Optional[float] = None
    score_detail: Optional[Dict[str, Any]] = None
    trend: Optional[str] = None
    trend_points: Optional[List[Dict[str, Any]]] = None
    gross_margin: Optional[float] = None
    # FBA 成本字段
    package_dimensions: Optional[str] = ""
    package_weight_lb: Optional[float] = None
    purchase_cost: Optional[float] = None
    freight_cost: Optional[float] = None
    fba_estimate: Optional[Dict[str, Any]] = None


class ProcurementMatchRequest(BaseModel):
    """采购价匹配请求。"""

    candidates: List[Dict[str, Any]] = Field(default_factory=list, description="采购价候选列表")
    target_specs: Dict[str, str] = Field(default_factory=dict, description="目标商品规格")
    require_specs: List[str] = Field(default_factory=list, description="必须一致的规格键")
    max_price: Optional[float] = Field(None, description="采购价上限")
    max_moq: Optional[int] = Field(None, description="最大起订量")


class FbaEstimateRequest(BaseModel):
    """FBA 费用预估请求。"""

    length_in: float = Field(gt=0, description="包装长（英寸）")
    width_in: float = Field(gt=0, description="包装宽（英寸）")
    height_in: float = Field(gt=0, description="包装高（英寸）")
    weight_lb: float = Field(gt=0, description="实重（磅）")
    price: Optional[float] = Field(None, ge=0, description="售价（低价判定用）")
    is_peak: bool = Field(False, description="是否旺季")
    purchase_cost: Optional[float] = Field(None, ge=0, description="采购价")
    freight: Optional[float] = Field(None, ge=0, description="头程分摊")


class RulesOut(BaseModel):
    """用户配置的筛选与权重规则。"""

    version: int = 1
    exclude_keywords: List[str] = Field(default_factory=list)
    min_price: float = 0.0
    max_price: float = 0.0
    min_rating: float = 0.0
    min_reviews: int = 0
    max_days_since_listed: int = 0
    min_days_since_listed: int = 0
    require_listed_days: bool = False
    require_rating: bool = False
    max_rank: int = 0
    weights: Dict[str, float] = Field(default_factory=dict)
    rank_rise_threshold: int = 0
    min_appearances: int = 1
    trend_bonus_max: float = 0.0
    min_score_dimensions: int = 0


class RulesUpdate(BaseModel):
    """规则更新请求（所有字段可选，局部更新）。"""

    exclude_keywords: Optional[List[str]] = None
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    min_rating: Optional[float] = None
    min_reviews: Optional[int] = None
    max_days_since_listed: Optional[int] = None
    min_days_since_listed: Optional[int] = None
    require_listed_days: Optional[bool] = None
    require_rating: Optional[bool] = None
    max_rank: Optional[int] = None
    weights: Optional[Dict[str, float]] = None
    rank_rise_threshold: Optional[int] = None
    min_appearances: Optional[int] = None
    trend_bonus_max: Optional[float] = None
    min_score_dimensions: Optional[int] = None


class SystemConfigOut(BaseModel):
    """系统参数输出。"""

    browser_mode: str = "auto"
    cdp_port: int
    cdp_host: str
    chrome_path: str = ""
    headless: bool = True
    us_zipcode: str = "10001"
    proxy_type: str = "system"
    proxy_host: str = ""
    proxy_port: int = 0
    listen_proxy_port: int = 3555
    listen_api_port: int = 3556
    nav_hard_wait: int
    category_gap_seconds: int
    min_same_category_gap_minutes: int
    daily_request_budget: int
    captcha_cooldown_minutes: int
    schedule_interval_minutes: int
    enabled: bool
    reuse_existing_tab: bool
    max_categories_per_run: int
    # 当前进程实际生效的代理（只读展示，不写回 config）
    proxy_active: str = ""


class SystemConfigUpdate(BaseModel):
    """系统参数更新请求。"""

    browser_mode: Optional[str] = None
    cdp_port: Optional[int] = None
    cdp_host: Optional[str] = None
    chrome_path: Optional[str] = None
    headless: Optional[bool] = None
    us_zipcode: Optional[str] = None
    proxy_type: Optional[str] = None
    proxy_host: Optional[str] = None
    proxy_port: Optional[int] = None
    listen_proxy_port: Optional[int] = None
    listen_api_port: Optional[int] = None
    nav_hard_wait: Optional[int] = None
    category_gap_seconds: Optional[int] = None
    min_same_category_gap_minutes: Optional[int] = None
    daily_request_budget: Optional[int] = None
    captcha_cooldown_minutes: Optional[int] = None
    schedule_interval_minutes: Optional[int] = None
    enabled: Optional[bool] = None
    reuse_existing_tab: Optional[bool] = None
    max_categories_per_run: Optional[int] = None


class RunOut(BaseModel):
    """采集任务记录输出。"""

    id: int
    started_at: datetime
    finished_at: Optional[datetime] = None
    status: str
    trigger: str
    categories_total: int
    categories_ok: int
    items_total: int
    message: str = ""


class GuardStatus(BaseModel):
    """防风控状态输出。"""

    daily_used: int
    daily_budget: int
    cooldown_until: Optional[str] = None
    in_cooldown: bool
    last_fetches: Dict[str, str] = Field(default_factory=dict)


class SelectRequest(BaseModel):
    """手动触发优选请求。"""

    category_id: Optional[str] = Field(None, description="为空表示全部启用类目")
    limit: int = Field(60, ge=1, le=500, description="返回条数上限")


class ApiResponse(BaseModel):
    """统一响应包装。"""

    success: bool = True
    message: str = ""
    data: Any = None
