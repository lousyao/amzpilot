"""站点管理：内置亚马逊各国家站点。

设计参考成熟项目的站点管理模型（名称 / 域名 / 地址 / 优先级 / 认证 / 限流），
为后续多站点选品能力打好基础。

当前阶段：
- 内置亚马逊各站点（美国/英国/德国/日本/加拿大/法国/意大利/西班牙/澳大利亚/墨西哥…）
- 每个站点可设是否启用、优先级
- 采集器按站点域名构造 URL 与选择器

未来可扩展：站点级 Cookie/UA 切换、站点独立限流、站点独立选品规则。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------- 内置站点

# 站点定义：key / 显示名 / 域名 / 语言 / 货币 / 优先级
BUILTIN_SITES: List[Dict[str, Any]] = [
    {"key": "us", "name": "美国", "domain": "www.amazon.com", "lang": "en_US", "currency": "USD", "pri": 0, "enabled": True},
    {"key": "uk", "name": "英国", "domain": "www.amazon.co.uk", "lang": "en_GB", "currency": "GBP", "pri": 1, "enabled": False},
    {"key": "de", "name": "德国", "domain": "www.amazon.de", "lang": "de_DE", "currency": "EUR", "pri": 2, "enabled": False},
    {"key": "jp", "name": "日本", "domain": "www.amazon.co.jp", "lang": "ja_JP", "currency": "JPY", "pri": 3, "enabled": False},
    {"key": "ca", "name": "加拿大", "domain": "www.amazon.ca", "lang": "en_CA", "currency": "CAD", "pri": 4, "enabled": False},
    {"key": "fr", "name": "法国", "domain": "www.amazon.fr", "lang": "fr_FR", "currency": "EUR", "pri": 5, "enabled": False},
    {"key": "it", "name": "意大利", "domain": "www.amazon.it", "lang": "it_IT", "currency": "EUR", "pri": 6, "enabled": False},
    {"key": "es", "name": "西班牙", "domain": "www.amazon.es", "lang": "es_ES", "currency": "EUR", "pri": 7, "enabled": False},
    {"key": "au", "name": "澳大利亚", "domain": "www.amazon.com.au", "lang": "en_AU", "currency": "AUD", "pri": 8, "enabled": False},
    {"key": "mx", "name": "墨西哥", "domain": "www.amazon.com.mx", "lang": "es_MX", "currency": "MXN", "pri": 9, "enabled": False},
    {"key": "br", "name": "巴西", "domain": "www.amazon.com.br", "lang": "pt_BR", "currency": "BRL", "pri": 10, "enabled": False},
    {"key": "sg", "name": "新加坡", "domain": "www.amazon.sg", "lang": "en_SG", "currency": "SGD", "pri": 11, "enabled": False},
    {"key": "ae", "name": "阿联酋", "domain": "www.amazon.ae", "lang": "en_AE", "currency": "AED", "pri": 12, "enabled": False},
    {"key": "sa", "name": "沙特", "domain": "www.amazon.sa", "lang": "en_SA", "currency": "SAR", "pri": 13, "enabled": False},
    {"key": "tr", "name": "土耳其", "domain": "www.amazon.com.tr", "lang": "tr_TR", "currency": "TRY", "pri": 14, "enabled": False},
    {"key": "nl", "name": "荷兰", "domain": "www.amazon.nl", "lang": "nl_NL", "currency": "EUR", "pri": 15, "enabled": False},
    {"key": "pl", "name": "波兰", "domain": "www.amazon.pl", "lang": "pl_PL", "currency": "PLN", "pri": 16, "enabled": False},
    {"key": "se", "name": "瑞典", "domain": "www.amazon.se", "lang": "sv_SE", "currency": "SEK", "pri": 17, "enabled": False},
]

# key → 站点定义
_SITE_MAP = {s["key"]: s for s in BUILTIN_SITES}


@dataclass
class SiteInfo:
    """站点信息。"""

    key: str
    name: str
    domain: str
    lang: str = "en_US"
    currency: str = "USD"
    pri: int = 0
    enabled: bool = True
    # 站点级覆盖配置（未来：cookie / ua / 独立限流）
    note: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "domain": self.domain,
            "lang": self.lang,
            "currency": self.currency,
            "pri": self.pri,
            "enabled": self.enabled,
            "note": self.note or {},
        }

    @property
    def base_url(self) -> str:
        return f"https://{self.domain}"


def list_sites() -> List[SiteInfo]:
    """列出全部内置站点（按优先级排序）。"""
    return [
        SiteInfo(
            key=s["key"],
            name=s["name"],
            domain=s["domain"],
            lang=s.get("lang", "en_US"),
            currency=s.get("currency", "USD"),
            pri=s.get("pri", 0),
            enabled=s.get("enabled", True),
        )
        for s in sorted(BUILTIN_SITES, key=lambda x: x.get("pri", 0))
    ]


def get_site(key: str) -> Optional[SiteInfo]:
    """按 key 取站点。"""
    s = _SITE_MAP.get((key or "").lower())
    if not s:
        return None
    return SiteInfo(
        key=s["key"],
        name=s["name"],
        domain=s["domain"],
        lang=s.get("lang", "en_US"),
        currency=s.get("currency", "USD"),
        pri=s.get("pri", 0),
        enabled=s.get("enabled", True),
    )


def active_site() -> SiteInfo:
    """当前采集站点（配置 system.site，默认美国站）。

    所有拼 URL 的地方都从这里取域名，多站点适配时只改配置，不改采集器。
    """
    from app.core.config import config

    key = str(config.get("system", "site", default="us") or "us")
    return get_site(key) or get_site("us")


def enabled_sites() -> List[SiteInfo]:
    """已启用的站点。"""
    return [s for s in list_sites() if s.enabled]


def build_url(site_key: str, path: str) -> str:
    """按站点拼 URL。

    Args:
        site_key: 站点 key（如 us / jp）。
        path: 站内路径（如 /gp/new-releases/pet-supplies/566910）。

    Returns:
        完整 URL；站点不存在时回退到美国站。
    """
    site = get_site(site_key) or get_site("us")
    path = path if path.startswith("/") else "/" + path
    return f"{site.base_url}{path}"


def parse_site_from_url(url: str) -> Optional[SiteInfo]:
    """从 URL 反查所属站点。

    🔴 必须按域名【边界】匹配，不能用子串包含：
       ``www.amazon.com.au`` 会被 ``www.amazon.com`` 的子串检查命中，
       导致澳洲站被误判成美国站（拿到的价格币种就错了）。
       做法：取 URL 里的主机名，要求等于域名或以「域名.」结尾。
    """
    if not url:
        return None
    # 取主机名（去掉协议、路径、端口、查询串）
    host = url.strip().lower()
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    host = host.split("@")[-1].split(":")[0]

    for s in BUILTIN_SITES:
        domain = s["domain"].lower()
        # 同时匹配裸域名（amazon.com.mx）与带 www 的形式
        bare = domain[4:] if domain.startswith("www.") else domain
        if (
            host == domain
            or host == bare
            or host.endswith("." + domain)
            or host.endswith("." + bare)
        ):
            return get_site(s["key"])
    return None


def update_site(key: str, **fields: Any) -> Dict[str, Any]:
    """更新站点设置（启用状态、优先级等）。

    站点是内置的，状态存在配置文件里 —— 这样打包后用户可自行开关站点。
    """
    from app.core.config import config

    site = get_site(key)
    if site is None:
        return {"ok": False, "message": f"未知站点：{key}"}

    settings = config.get("sites", default={}) or {}
    entry = dict(settings.get(key) or {})
    if "enabled" in fields and fields["enabled"] is not None:
        entry["enabled"] = bool(fields["enabled"])
    if "pri" in fields and fields["pri"] is not None:
        entry["pri"] = int(fields["pri"])
    if "name" in fields and fields["name"]:
        entry["name"] = str(fields["name"])
    settings[key] = entry
    config.replace_section("sites", settings)

    return {"ok": True, "message": f"已更新站点 {site.name}", "data": _site_dict_with_settings(site, settings)}


def _site_dict_with_settings(site: SiteInfo, settings: Dict[str, Any]) -> Dict[str, Any]:
    """合并配置覆盖后的站点字典。"""
    entry = (settings or {}).get(site.key) or {}
    data = site.to_dict()
    if "enabled" in entry:
        data["enabled"] = bool(entry["enabled"])
    if "pri" in entry:
        data["pri"] = int(entry["pri"])
    if entry.get("name"):
        data["name"] = entry["name"]
    return data


def list_sites_with_settings() -> List[Dict[str, Any]]:
    """列出站点（含用户配置覆盖）。"""
    from app.core.config import config

    settings = config.get("sites", default={}) or {}
    return [_site_dict_with_settings(s, settings) for s in list_sites()]
