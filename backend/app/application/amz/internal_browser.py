"""AmzPilot 内置浏览器：程序自带 Chromium，用于 Amazon 页面采集。

和 V1 的内置浏览器是同一套思路，不使用用户本机的 Chrome、也不依赖调试端口：

- 由 AmzPilot 自己拉起 Chromium（随包/Playwright 缓存里的可执行文件），用固定
  user-data-dir 持久保存 Amazon 登录态，站点里的 Cookie 每次补齐；
- 全局串行复用同一个上下文，单页抓完立即关闭页面，降低风控概率；
- 等 ``#productTitle`` 出现、等 ``load``、再滚到底触发懒加载，最后额外等待一段时间才读 HTML，
  避免「壳子加载完但属性表/销量区还没渲染」。

运行参数取自「设定 → 站点 → 站点选项」（``AMZ_INTERNAL_BROWSER_*``），站点记录里的
``settings`` 可以按站点覆盖。CDP 通道只留作开发调试，默认关闭，见
``app.application.amz.cdp``。
"""

from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from app.runtime.config import settings
from app.runtime.log import logger

_LOCK = asyncio.Lock()
_playwright: Any = None
_context: Any = None

PROFILE_DIR_NAME = "amz-browser-profile"
DETAIL_READY_SELECTOR = (
    "#prodDetails, #detailBullets_feature_div, table.prodDetTable, "
    "#productDetails_techSpec_section_1, #productOverview_feature_div"
)
_BLOCK_MARKERS = (
    "enter the characters you see below",
    "api-services-support@amazon.com",
    "to discuss automated access to amazon data",
)


def _site_settings(site: Any) -> dict[str, Any]:
    """站点记录里的覆盖项；直接传 ORM 站点时也兼容。"""
    value = getattr(site, "settings", None)
    return value if isinstance(value, dict) else {}


def browser_headless(site: Any) -> bool:
    """无头开关：站点覆盖优先，其次是「站点选项」里的全局配置。"""
    override = _site_settings(site).get("browser_headless")
    if override is not None:
        return bool(override)
    return bool(getattr(settings, "AMZ_INTERNAL_BROWSER_HEADLESS", True))


def browser_wait_ms(site: Any) -> int:
    """渲染后的额外等待毫秒数：站点覆盖优先，其次全局配置。"""
    override = _site_settings(site).get("browser_wait_ms")
    if override not in (None, ""):
        try:
            return max(0, int(override))
        except (TypeError, ValueError):
            pass
    try:
        return max(0, int(getattr(settings, "AMZ_INTERNAL_BROWSER_WAIT_MS", 2500)))
    except (TypeError, ValueError):
        return 2500


def detail_channel(site: Any) -> str:
    """详情抓取通道：browser（默认）/ http / cdp。"""
    return str(_site_settings(site).get("detail_channel") or "browser").lower()


def cdp_enabled(site: Any) -> bool:
    """CDP 是否启用：站点开关或「站点选项」里的全局开关，默认关闭。"""
    if _site_settings(site).get("use_cdp"):
        return True
    return bool(getattr(settings, "AMZ_DETAIL_CDP_ENABLED", False))


def cdp_address(site: Any) -> Optional[str]:
    """CDP 地址：站点覆盖优先，其次全局配置，最后交给环境变量/默认端口。"""
    value = _site_settings(site).get("cdp_url") or getattr(settings, "AMZ_DETAIL_CDP_URL", None)
    return str(value) if value else None


def _profile_dir() -> Path:
    """内置浏览器的用户配置目录，随 CONFIG 目录一起备份。"""
    path = Path(settings.CONFIG_PATH) / PROFILE_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def chrome_executable() -> Optional[str]:
    """定位可用的 Chromium：环境变量优先，其次 Playwright 缓存与随包 runtime。"""
    explicit = os.getenv("AMZ_CHROMIUM_EXECUTABLE")
    if explicit and Path(explicit).exists():
        return explicit

    roots: list[Path] = []
    local_appdata = os.getenv("LOCALAPPDATA")
    if local_appdata:
        roots.append(Path(local_appdata) / "ms-playwright")
    roots.extend(
        [
            Path.home() / ".cache" / "ms-playwright",
            Path.home() / "Library" / "Caches" / "ms-playwright",
            Path(settings.ROOT_PATH).parent / "runtime" / "browsers",
            Path(settings.ROOT_PATH) / "runtime" / "browsers",
        ]
    )
    relative_paths = (
        "chrome-win64/chrome.exe",
        "chrome-win/chrome.exe",
        "chrome-linux/chrome",
        "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
    )
    for root in roots:
        if not root.exists():
            continue
        for item in sorted(root.glob("chromium-*"), reverse=True):
            for relative in relative_paths:
                candidate = item / relative
                if candidate.exists():
                    return str(candidate)
    return None


def looks_blocked(html: str) -> bool:
    """判断返回的是不是验证码/反爬拦截页。"""
    if not html:
        return True
    head = html[:12000].lower()
    return any(marker in head for marker in _BLOCK_MARKERS)


def _proxy_for(site: Any) -> Optional[str]:
    """返回 Playwright 用的代理地址。

    ``SiteConfig.proxy`` 已经是 URL 字符串；直接传 ORM 站点时它是开关值，
    需要再按 MP 的系统代理配置解析。
    """
    proxy = getattr(site, "proxy", None)
    if isinstance(proxy, str):
        return proxy or None
    if not proxy:
        return None
    proxies = settings.PROXY or {}
    return proxies.get("https") or proxies.get("http") or None


def _cookie_items(cookie: str, base_url: str) -> list[dict[str, Any]]:
    """把站点里存的 Cookie 字符串转成 Playwright 的 add_cookies 结构。"""
    host = urlparse(base_url).hostname or "www.amazon.com"
    domain = host if host.startswith("www.") else f"www.{host}"
    items: list[dict[str, Any]] = []
    for part in (cookie or "").split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if not name:
            continue
        items.append(
            {
                "name": name,
                "value": value.strip(),
                "domain": f".{domain.removeprefix('www.')}",
                "path": "/",
            }
        )
    return items


async def _open_context(site: Any) -> Any:
    """懒启动并复用同一个持久化 Chromium 上下文。"""
    global _playwright, _context
    if _context is not None:
        return _context

    from playwright.async_api import async_playwright

    headless = browser_headless(site)
    kwargs: dict[str, Any] = {
        "user_data_dir": str(_profile_dir()),
        "headless": headless,
        "locale": "en-US",
        "timezone_id": "America/New_York",
        "viewport": {"width": 1440, "height": 960},
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-dev-shm-usage",
        ],
    }
    executable = chrome_executable()
    if executable:
        kwargs["executable_path"] = executable
    if getattr(site, "ua", None):
        kwargs["user_agent"] = site.ua
    proxy = _proxy_for(site)
    if proxy:
        kwargs["proxy"] = {"server": proxy}

    _playwright = await async_playwright().start()
    try:
        _context = await _playwright.chromium.launch_persistent_context(**kwargs)
    except Exception:
        with suppress(Exception):
            await _playwright.stop()
        _playwright = None
        raise
    _context.set_default_timeout(60000)
    logger.info("[amz-browser] AmzPilot 内置浏览器已启动（headless=%s，profile=%s）", headless, _profile_dir())
    return _context


async def _reset_context() -> None:
    """上下文异常时重建，避免后续请求全部失败。"""
    global _playwright, _context
    context, playwright = _context, _playwright
    _context = None
    _playwright = None
    if context is not None:
        with suppress(Exception):
            await context.close()
    if playwright is not None:
        with suppress(Exception):
            await playwright.stop()


async def fetch_html(
    site: Any,
    url: str,
    *,
    wait_selector: Optional[str] = DETAIL_READY_SELECTOR,
    ready_selector: Optional[str] = None,
    wait_ms: Optional[int] = None,
    timeout: Optional[float] = None,
    scroll: bool = True,
) -> str:
    """用内置浏览器打开页面，等内容真正渲染后再返回 HTML。

    :param site: ``AmzSite`` 站点记录，提供 Cookie/UA/代理/超时
    :param url: 目标页面地址
    :param wait_selector: 先等这个选择器出现（详情页是属性表/详情块）
    :param ready_selector: 页面骨架选择器，默认 ``#productTitle``
    :param wait_ms: 内容就位后额外等待的毫秒数
    :param timeout: 导航超时秒数
    :param scroll: 是否分屏滚动触发懒加载
    :return: 页面 HTML
    """
    extra_wait = int(wait_ms if wait_ms is not None else browser_wait_ms(site))
    nav_timeout = int((timeout or getattr(site, "timeout", 0) or 60) * 1000)
    skeleton = ready_selector or "#productTitle"

    async with _LOCK:
        context = await _open_context(site)
        cookies = _cookie_items(getattr(site, "cookie", "") or "", getattr(site, "base_url", "") or "")
        if cookies:
            with suppress(Exception):
                await context.add_cookies(cookies)

        page = await context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=nav_timeout)
            with suppress(Exception):
                await page.wait_for_selector(skeleton, timeout=20000)
            with suppress(Exception):
                await page.wait_for_load_state("load", timeout=15000)
            if scroll:
                for ratio in (0.35, 0.7, 1.0):
                    with suppress(Exception):
                        await page.evaluate(
                            "(ratio) => window.scrollTo(0, document.body.scrollHeight * ratio)",
                            ratio,
                        )
                    await page.wait_for_timeout(500)
            if wait_selector:
                with suppress(Exception):
                    await page.wait_for_selector(wait_selector, timeout=10000)
            await page.wait_for_timeout(max(0, extra_wait))
            html = await page.content()
        finally:
            with suppress(Exception):
                await page.close()
    return html


async def close_browser() -> None:
    """停止内置浏览器，供进程退出或配置切换时调用。"""
    await _reset_context()
