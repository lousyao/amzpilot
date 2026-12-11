"""
Amazon 站点与采集接口的数据结构。
"""

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class AmzSitePayload(BaseModel):
    """新增或更新 Amazon 站点。"""

    name: str = Field(..., min_length=1, max_length=64, description="站点名称，例如 美国")
    marketplace: str = Field(..., min_length=2, max_length=16, description="市场代码，例如 US")
    domain: str = Field(..., min_length=3, max_length=128, description="主域名，例如 www.amazon.com")
    base_url: str = Field(..., min_length=8, max_length=255, description="站点根地址")
    currency: str = Field(default="USD", max_length=8)
    language: str = Field(default="en_US", max_length=16)
    zipcode: Optional[str] = Field(default="10001", max_length=16)
    cookie: Optional[str] = Field(default=None, description="浏览器会话 Cookie")
    ua: Optional[str] = Field(default=None, description="请求 User-Agent")
    proxy: int = Field(default=0, ge=0, le=1, description="是否走系统代理")
    timeout: int = Field(default=30, ge=5, le=120)
    request_interval: float = Field(default=2.0, ge=0.5, le=30)
    pri: int = Field(default=0)
    is_active: bool = True
    collect_enabled: bool = Field(default=True, description="是否参与后台定时采集")
    settings: dict[str, Any] = Field(default_factory=dict)


class AmzSiteCollectToggle(BaseModel):
    """单站点采集开关。"""

    enabled: bool = Field(..., description="是否参与后台定时采集")


class AmzCollectRequest(BaseModel):
    """启动一次 Amazon 采集。"""

    site_id: Optional[int] = Field(default=None, description="站点 ID；为空时采集所有启用站点")
    mode: Literal["tree", "products", "full"] = Field(default="full", description="tree=类目树，products=叶子商品，full=两者")
    max_categories: Optional[int] = Field(default=None, ge=1, le=1000, description="本次最多采集叶子类目数")


class AmzCategoryUpdate(BaseModel):
    """类目采集开关与优先级。"""

    is_collect_enabled: Optional[bool] = None
    priority: Optional[int] = None
    pin_days: Optional[int] = Field(default=None, ge=0, le=30, description="置顶天数，0 表示取消置顶")


class AmzCategoryBatchUpdate(BaseModel):
    """按目录树整组切换采集/跳过。

    父节点切换默认连带全部后代，避免只关父节点、叶子仍在采集的半生效状态。
    """

    site_id: Optional[int] = None
    node_ids: list[str] = Field(default_factory=list, description="要切换的类目 node_id")
    is_collect_enabled: bool
    include_descendants: bool = True
    all: bool = Field(default=False, description="切换当前站点全部类目")


class AmzLibraryAddRequest(BaseModel):
    """手动加入自选库或竞品库；选品库后续由规则自动写入。"""

    site_id: Optional[int] = None
    asin: str = Field(..., min_length=10, max_length=16, description="Amazon ASIN")
    note: str = Field(default="", max_length=2000)


class AmzLibraryRefreshRequest(BaseModel):
    """切换国家后重新采集某个站点三库的详情。"""

    site_id: Optional[int] = None
    kinds: list[str] = Field(
        default_factory=lambda: ["selection", "watchlist", "competitor"],
        description="要重采的商品库类型",
    )
    force: bool = Field(default=False, description="True 时忽略 24 小时缓存，强制重抓")


class AmzSelectionScanRequest(BaseModel):
    """按选品规则扫描商品库。"""

    site_id: Optional[int] = None
    rule_ids: list[str] = Field(default_factory=list, description="只跑指定规则；为空表示全部规则")
    limit: int = Field(default=3000, ge=1, le=50000, description="本次最多扫描的商品数")
    queue_limit: int = Field(default=20, ge=0, le=200, description="命中后最多排队抓多少个详情")
    dry_run: bool = Field(default=True, description="试跑只返回命中统计，不写入待确认库")

