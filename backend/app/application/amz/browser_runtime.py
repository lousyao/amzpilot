"""AmzPilot 浏览器运行时：直接用 MoviePilot 内置的 CloakBrowser 内核。

MoviePilot v3 的浏览器栈就是 ``cloakbrowser``（定制反检测 Chromium）：

- 内核由 cloakbrowser 自己下载并缓存（``CLOAKBROWSER_CACHE_DIR`` 可改到 data 目录，
  ``CLOAKBROWSER_BINARY_PATH`` 可指向已装好的内核）；
- 启动入口 ``launch_persistent_context(_async)`` 已被
  ``app.adapters.network.browser`` 统一接管（并发名额、关闭预算、取消边界），
  所以这里不再自造 ``executable_path``、也不再常驻 CDP 9222 端口。

本模块只做三件事：拼启动参数、把代理统一成 cloakbrowser 的形式、暴露内核路径给状态展示。
"""

from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import Any, Optional

from app.runtime.log import logger

_VIEWPORT = {"width": 1440, "height": 960}


def _as_proxy(value: Any) -> Any:
    """把 "http://host:port" / {"server": ...} 统一成 cloakbrowser 接受的写法。"""
    if not value:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("server") or value.get("https") or value.get("http")
    return None


def proxy_for_site(site: Any) -> Optional[str]:
    """站点级代理优先，其次是全局 PROXY 配置。"""
    raw = getattr(site, "proxy", None)
    if raw:
        return _as_proxy(raw) if isinstance(raw, str) else None
    try:
        from app.runtime.config import settings

        proxies = settings.PROXY or {}
        return proxies.get("https") or proxies.get("http")
    except Exception:
        return None


async def open_persistent_context(
    profile_dir: Path | str,
    *,
    headless: bool = True,
    locale: str = "en-US",
    timezone: str = "America/New_York",
    proxy: Any = None,
    user_agent: Optional[str] = None,
    humanize: Optional[bool] = None,
) -> Any:
    """按 MP 的方式启动一个持久化 CloakBrowser 上下文（同一 profile 复用登录态）。"""
    from cloakbrowser import launch_persistent_context_async

    directory = Path(profile_dir)
    with suppress(OSError):
        directory.mkdir(parents=True, exist_ok=True)

    kwargs: dict[str, Any] = {
        "user_data_dir": str(directory),
        "headless": bool(headless),
        "locale": locale,
        "timezone": timezone,
        "viewport": dict(_VIEWPORT),
    }
    proxy_url = _as_proxy(proxy)
    if proxy_url:
        kwargs["proxy"] = proxy_url
    if user_agent:
        kwargs["user_agent"] = user_agent
    if humanize is not None:
        kwargs["humanize"] = bool(humanize)

    context = await launch_persistent_context_async(**kwargs)
    with suppress(Exception):
        context.set_default_timeout(60000)
    logger.info("[amz-browser] CloakBrowser 已启动（headless=%s，profile=%s）", headless, directory)
    return context


def kernel_path() -> Optional[str]:
    """已就绪的 MP 内核路径；未下载时返回 None（首次采集会自动下载）。"""
    override = os.environ.get("CLOAKBROWSER_BINARY_PATH")
    if override:
        return override if Path(override).is_file() else None
    try:
        from cloakbrowser.config import get_binary_path

        path = get_binary_path()
        return str(path) if Path(path).is_file() else None
    except Exception:
        return None
