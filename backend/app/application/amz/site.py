"""
Amazon 站点配置与请求参数。

设计沿用 MP 站点管理语义：优先级、启用状态、Cookie/UA、代理、超时和请求间隔都由
站点记录统一维护；Amazon 专属的采集参数放在 settings JSON 中，新增市场时只加一条站点。
"""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.amz import AmzCategory, AmzProduct, AmzRun, AmzSite
from app.runtime.config import settings

# 站点种子落库串行化：开屏时多个接口会同时 ensure 同一 marketplace
_ENSURE_SITE_LOCK = asyncio.Lock()

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "collect_mode": "leaves",
    "interval_minutes": 2,
    "max_categories_per_run": 50,
    "tree_max_depth": 8,
    "tree_max_nodes": 3000,
    "tree_batch_size": 300,
    "category_root_path": "/gp/bestsellers",
    "product_path_template": "/dp/{asin}",
    # 采集通道：browser = 内置浏览器（默认，随程序起无头 Chromium）
    # http = 纯 httpx（最省资源，但详情页容易吃验证码）
    "detail_channel": "browser",
    "browser_headless": True,
    "browser_wait_ms": 2500,
    # CDP 只留给开发调试，默认关闭
    "use_cdp": False,
    "cdp_url": "",
    "cdp_wait_seconds": 3,
}

# 站点角色：marketplace = 采集市场（Amazon），supplier = 货源平台（1688）。
# 角色放在 settings 里，避免给已有 amz_sites 表加列做迁移。
ROLE_MARKETPLACE = "marketplace"
ROLE_SUPPLIER = "supplier"

# 1688 货源站点的默认参数：比 Amazon 更慢的节奏 + 日配额 + 图搜开关。
SUPPLIER_SETTINGS: dict[str, Any] = {
    "role": ROLE_SUPPLIER,
    "platform": "1688",
    "search_path": "/selloffer/offer_search.htm",
    "image_search_path": "/youyuan/index.htm",
    # 1688 对同一账号的并发更敏感：单账号串行、间隔不低于 8 秒
    "interval_seconds": 8,
    "daily_quota": 200,
    "captcha_breaker": 3,
    "image_search": True,
    "browser_headless": True,
    "browser_wait_ms": 3000,
    "use_cdp": False,
    "cdp_url": "",
}



def merged_settings(site: AmzSite) -> dict[str, Any]:
    """把站点 JSON 设置与默认值合并，避免旧记录缺字段。"""
    base = SUPPLIER_SETTINGS if is_supplier_site(site) else DEFAULT_SETTINGS
    result = dict(base)
    if isinstance(site.settings, dict):
        result.update(site.settings)
    return result


def site_role(site: AmzSite) -> str:
    """读取站点角色：settings.role 优先，其次按市场代码兜底。

    采集器可能传入只带请求字段的轻量站点对象，这里全部用 getattr 兜底。
    """
    role = ""
    raw_settings = getattr(site, "settings", None)
    if isinstance(raw_settings, dict):
        role = str(raw_settings.get("role") or "").strip().lower()
    if role in {ROLE_MARKETPLACE, ROLE_SUPPLIER}:
        return role
    marketplace = getattr(site, "marketplace", "") or ""
    return ROLE_SUPPLIER if str(marketplace).upper() == "1688" else ROLE_MARKETPLACE


def is_supplier_site(site: AmzSite) -> bool:
    """是否货源站点（1688），货源站点不参与 Amazon 采集与调度。"""
    return site_role(site) == ROLE_SUPPLIER


def collect_enabled(site: AmzSite) -> bool:
    """读取站点采集开关。

    老库补列前该字段可能为 None，按“开启”处理，保持历史行为不变。
    """
    value = getattr(site, "collect_enabled", None)
    if value is None:
        return True
    return bool(value)


def request_headers(site: AmzSite) -> dict[str, str]:
    """生成请求头。Amazon 站点强制美元/英文，避免被区域重定向成 CNY。

    入参可能是采集器构造的轻量对象，字段一律 getattr 兜底。
    """
    cookie = (getattr(site, "cookie", "") or "").strip()
    headers = {
        "User-Agent": getattr(site, "ua", "") or DEFAULT_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    }
    if is_supplier_site(site):
        # 1688 不能注入 Amazon 的 i18n-prefs/lc-main，否则会被当成异常会话
        headers["Accept-Language"] = "zh-CN,zh;q=0.9,en;q=0.8"
        headers["Cookie"] = cookie
        headers["Referer"] = getattr(site, "base_url", "") or "https://www.1688.com"
        return headers
    currency_cookie = f"i18n-prefs={getattr(site, 'currency', '') or 'USD'}"
    language_cookie = f"lc-main={getattr(site, 'language', '') or 'en_US'}"
    cookie_parts = [item.strip() for item in cookie.split(";") if item.strip()]
    if not any(item.startswith("i18n-prefs=") for item in cookie_parts):
        cookie_parts.append(currency_cookie)
    if not any(item.startswith("lc-main=") for item in cookie_parts):
        cookie_parts.append(language_cookie)
    headers["Accept-Language"] = "en-US,en;q=0.9"
    headers["Cookie"] = "; ".join(cookie_parts)
    headers["Upgrade-Insecure-Requests"] = "1"
    return headers


def proxy_url(site: AmzSite) -> Optional[str]:
    """按站点开关返回 MP 系统代理地址。"""
    if not site.proxy:
        return None
    proxies = settings.PROXY or {}
    return proxies.get("https") or proxies.get("http")


def normalize_base_url(value: str) -> str:
    """去掉站点根地址末尾斜杠。"""
    return value.strip().rstrip("/")


async def _ensure_site(
    db: AsyncSession,
    marketplace: str,
    factory: Callable[[], AmzSite],
) -> AmzSite:
    """按 marketplace 幂等落站点记录。

    amz_sites.marketplace 有唯一约束，而「站点列表 / 三库 / 搜索 / 成本 / 采集」
    多个入口会在开屏时并发调用 ensure_*：先查后插的窗口里两个协程都可能查空，
    后插入的那个会撞 UNIQUE 约束把整个请求打成 500（前端表现为「站点不存在」）。
    这里用进程内锁串行化，并对并发插入撞约束的情况回滚后复读。
    """
    async with _ENSURE_SITE_LOCK:
        existing = (
            await db.execute(select(AmzSite).where(AmzSite.marketplace == marketplace))
        ).scalars().first()
        if existing:
            return existing
        site = factory()
        db.add(site)
        try:
            await db.commit()
        except IntegrityError:
            # 另一路请求刚刚插入同一 marketplace：回滚后按既有记录返回，不算失败
            await db.rollback()
            found = (
                await db.execute(select(AmzSite).where(AmzSite.marketplace == marketplace))
            ).scalars().first()
            if found:
                return found
            raise
        await db.refresh(site)
        return site


async def ensure_default_site(db: AsyncSession) -> AmzSite:
    """确保美国站存在，首次启动时自动落一条可编辑的站点记录。"""
    def build() -> AmzSite:
        return AmzSite(
            name="美国",
            marketplace="US",
            domain="www.amazon.com",
            base_url="https://www.amazon.com",
            currency="USD",
            language="en_US",
            zipcode="10001",
            cookie="i18n-prefs=USD; lc-main=en_US",
            ua=DEFAULT_UA,
            proxy=0,
            timeout=30,
            request_interval=2.0,
            pri=0,
            is_active=True,
            collect_enabled=True,
            settings=dict(DEFAULT_SETTINGS),
        )

    return await _ensure_site(db, "US", build)


async def ensure_canada_site(db: AsyncSession) -> AmzSite:
    """确保加拿大站存在。

    加拿大站默认「启用但采集关闭」：可以在右上角切到加拿大看/加商品，
    但后台调度不会主动去抓它，避免和多站点采集抢带宽与风控额度。
    """
    def build() -> AmzSite:
        return AmzSite(
            name="加拿大",
            marketplace="CA",
            domain="www.amazon.ca",
            base_url="https://www.amazon.ca",
            currency="CAD",
            language="en_CA",
            zipcode="M5V 3L9",
            cookie="i18n-prefs=CAD; lc-main=en_CA",
            ua=DEFAULT_UA,
            proxy=0,
            timeout=30,
            request_interval=2.0,
            pri=1,
            is_active=True,
            collect_enabled=False,
            settings=dict(DEFAULT_SETTINGS),
        )

    return await _ensure_site(db, "CA", build)


async def ensure_supplier_site(db: AsyncSession) -> AmzSite:
    """确保货源站点（1688）存在，首次进入站点管理时自动落一条可编辑记录。"""
    def build() -> AmzSite:
        return AmzSite(
            name="1688",
            marketplace="1688",
            domain="www.1688.com",
            base_url="https://www.1688.com",
            currency="CNY",
            language="zh_CN",
            zipcode=None,
            cookie="",
            ua=DEFAULT_UA,
            proxy=0,
            timeout=30,
            request_interval=8.0,
            pri=10,
            is_active=True,
            settings=dict(SUPPLIER_SETTINGS),
        )

    return await _ensure_site(db, "1688", build)


async def site_stats(db: AsyncSession, site_id: int) -> dict[str, Any]:
    """返回站点卡片需要的类目/商品/运行统计。"""
    categories = (
        await db.execute(
            select(
                func.count(AmzCategory.id),
                func.sum(cast(AmzCategory.is_leaf, Integer)),
            ).where(AmzCategory.site_id == site_id)
        )
    ).one()
    products = (
        await db.execute(
            select(func.count(AmzProduct.id)).where(AmzProduct.site_id == site_id)
        )
    ).scalar_one()
    runs = (
        await db.execute(
            select(AmzRun)
            .where(AmzRun.site_id == site_id)
            .order_by(AmzRun.started_at.desc(), AmzRun.id.desc())
            .limit(1)
        )
    ).scalars().first()
    return {
        "categories": int(categories[0] or 0),
        "leaf_categories": int(categories[1] or 0),
        "products": int(products or 0),
        "last_run": run_to_dict(runs) if runs else None,
    }


def site_to_dict(site: AmzSite, stats: dict[str, Any] | None = None) -> dict[str, Any]:
    """把 ORM 站点转成前端可直接消费的字典。"""
    return {
        "id": site.id,
        "name": site.name,
        "marketplace": site.marketplace,
        "role": site_role(site),
        "role_label": "货源站点" if is_supplier_site(site) else "亚马逊站点",
        "domain": site.domain,
        "base_url": site.base_url,
        "currency": site.currency,
        "language": site.language,
        "zipcode": site.zipcode,
        "cookie": site.cookie,
        "ua": site.ua,
        "proxy": site.proxy,
        "timeout": site.timeout,
        "request_interval": site.request_interval,
        "pri": site.pri,
        "is_active": site.is_active,
        "collect_enabled": collect_enabled(site),
        "settings": merged_settings(site),
        "last_test_at": site.last_test_at.isoformat() if site.last_test_at else None,
        "last_test_ok": site.last_test_ok,
        "last_error": site.last_error,
        "last_collect_at": site.last_collect_at.isoformat() if site.last_collect_at else None,
        **(stats or {}),
    }


def run_to_dict(run: AmzRun) -> dict[str, Any]:
    """采集运行记录序列化。"""
    return {
        "id": run.id,
        "site_id": run.site_id,
        "kind": run.kind,
        "status": run.status,
        "trigger": run.trigger,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "categories_total": run.categories_total,
        "categories_ok": run.categories_ok,
        "products_total": run.products_total,
        "message": run.message or "",
        "stats": run.stats_json or {},
    }
