"""内置浏览器：让用户在前端直接浏览亚马逊页面。

🔴 关键约束：亚马逊返回 ``X-Frame-Options: SAMEORIGIN``，
   **禁止被 iframe 直接嵌套**。所以「前端 iframe 直接嵌 amazon.com」行不通。

可行方案（本模块采用）：
   后端用真实浏览器打开页面 → 拿到渲染后的 DOM → 改写资源地址为后端代理
   → 前端 iframe 加载同源的代理地址。

资源改写要点：
- 图片/脚本/样式 → 指向后端代理接口，由后端带 Cookie 请求亚马逊再回传
- 表单 action、跳转链接 → 同样代理
- ``base`` 标签 → 指向代理前缀，相对路径就能自动落到代理上

这样前端看到的仍是「原生亚马逊页面」，但流量与登录态都走后端浏览器。
"""

from __future__ import annotations

import base64
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.antiban import guard
from app.core.config import config

# 代理前缀：必须与 API 路由前缀一致（前端 iframe 加载 /api/v1/browser/view，
# 页面里的相对资源要落到 /api/v1/browser/proxy）
API_PREFIX = "/api/v1"
PROXY_PREFIX = f"{API_PREFIX}/browser/proxy"

# 需要改写为代理地址的属性
_URL_ATTRS = ("src", "href", "action", "data-src", "poster", "srcset")

# 这些域名不走代理（亚马逊自己的静态资源代理太慢，且部分资源跨域限制严格）
_SKIP_PROXY_HOSTS = {
    "www.amazon.com",
}


@dataclass
class BrowserPage:
    """当前浏览页面状态。"""

    url: str = ""
    title: str = ""
    html: str = ""
    final_url: str = ""
    loaded_at: float = 0.0
    error: str = ""
    # 页面内可交互元素（用于前端提示）
    category_hint: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "final_url": self.final_url,
            "loaded_at": self.loaded_at,
            "error": self.error,
            "category_hint": self.category_hint,
        }


class BrowserService:
    """内置浏览器服务（单例，带互斥锁避免并发导航）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tab = None          # CDP TabHandle
        self._page = None         # playwright page（无头模式）
        self._pw = None
        self._browser = None
        self._context = None
        self._state = BrowserPage()

    # ---------------- 浏览器实例 ----------------

    def _ensure_page(self):
        """确保有一个可用的浏览器页面。

        🔴 与后台采集共用同一个浏览器运行时（``app.core.browser_runtime``）——
           同一 context → cookie / 登录态互通。
           后台采集撞到人机验证时，用户在这里手动过验证，后台立即可用。

        仅当显式设置 ``browser_mode=cdp``（开发调试）时才接管外部 Chrome。
        """
        with self._lock:
            mode = config.get("system", "browser_mode", default="headless")
            if mode == "cdp":
                tab = self._ensure_cdp_tab()
                if tab is not None:
                    return tab

            from app.core.browser_runtime import browser_runtime

            if not browser_runtime.ensure():
                raise RuntimeError(
                    browser_runtime.status().get("error") or "浏览器不可用"
                )
            if self._page is None:
                self._page = browser_runtime.new_page()
            return self._page

    def _ensure_cdp_tab(self):
        """接管外部 Chrome 的标签页（仅开发调试模式）。"""
        try:
            from app.collectors.cdp import ChromeClient

            host = config.get("system", "cdp_host", default="127.0.0.1")
            port = int(config.get("system", "cdp_port", default=9222) or 9222)
            client = ChromeClient(host, port)
            if client.available():
                if self._tab is None:
                    self._tab = client.open("https://www.amazon.com", hard_wait=2)
                return self._tab
        except Exception:
            pass
        return None

    def _ensure_headless(self):
        """无头模式页面。"""
        with self._lock:
            if self._page is not None:
                return self._page
            try:
                from playwright.sync_api import sync_playwright

                from app.core.runtime import browser_executable, setup_playwright_path

                setup_playwright_path()
                exe = browser_executable()
                if exe and exe.exists():
                    self._pw = sync_playwright().start()
                    self._browser = self._pw.chromium.launch(
                        headless=True,
                        executable_path=str(exe),
                        args=[
                            "--disable-blink-features=AutomationControlled",
                            "--no-sandbox",
                            "--disable-dev-shm-usage",
                        ],
                    )
                    self._context = self._browser.new_context(
                        user_agent=(
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/141.0.0.0 Safari/537.36"
                        ),
                        locale="en-US",
                        timezone_id="America/Los_Angeles",
                        viewport={"width": 1440, "height": 900},
                    )
                    self._context.add_init_script(
                        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
                    )
                    self._page = self._context.new_page()
                    return self._page
            except Exception as exc:
                raise RuntimeError(f"浏览器不可用：{exc}") from exc
        raise RuntimeError("浏览器不可用")

    # ---------------- 导航 ----------------

    def navigate(self, url: str, wait: int = 0) -> BrowserPage:
        """打开 URL 并抓取渲染后的 HTML。"""
        url = self._normalize_url(url)

        with self._lock:
            guard.check_budget()
            self._state = BrowserPage(url=url)

            try:
                page = self._ensure_page()
                is_cdp = not hasattr(page, "goto") or page.__class__.__name__ == "TabHandle"

                if is_cdp:
                    html, title, final_url = self._navigate_cdp(page, url, wait)
                else:
                    html, title, final_url = self._navigate_playwright(page, url, wait)

                guard.consume(1)
                rewritten = self._rewrite_html(html, final_url)
                self._state = BrowserPage(
                    url=url,
                    title=title,
                    html=rewritten,
                    final_url=final_url,
                    loaded_at=time.time(),
                    category_hint=self._extract_category_hint(final_url, title),
                )
            except Exception as exc:
                self._state.error = str(exc)
            return self._state

    def _navigate_cdp(self, tab, url: str, wait: int) -> tuple:
        """CDP 模式导航。"""
        tab.tab.js(f"location.href='{url}'")
        time.sleep(wait or int(config.get("system", "nav_hard_wait", default=22)))
        info = tab.tab.js(
            "(()=>({h:document.documentElement.outerHTML,"
            "t:document.title,u:location.href}))()"
        )
        if isinstance(info, dict):
            return info.get("h", ""), info.get("t", ""), info.get("u", url)
        return "", "", url

    def _navigate_playwright(self, page, url: str, wait: int) -> tuple:
        """Playwright 模式导航。"""
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        time.sleep(wait or int(config.get("system", "nav_hard_wait", default=22)))
        html = page.content()
        title = page.title()
        final_url = page.url
        return html, title, final_url

    @staticmethod
    def _normalize_url(url: str) -> str:
        """补全协议；非亚马逊域名直接放行。"""
        url = (url or "").strip()
        if not url:
            return "https://www.amazon.com"
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        return url

    # ---------------- HTML 改写 ----------------

    def _rewrite_html(self, html: str, base_url: str) -> str:
        """把页面里的资源地址改成后端代理地址。"""
        if not html:
            return html

        def proxy_url(target: str) -> str:
            if not target or target.startswith(("data:", "javascript:", "#", "mailto:")):
                return target
            if target.startswith("/"):
                target = "https://www.amazon.com" + target
            elif not target.startswith(("http://", "https://")):
                target = base_url.rstrip("/") + "/" + target
            return f"{PROXY_PREFIX}?u=" + _quote(target)

        # 1) 属性里的 URL
        def attr_repl(m: re.Match) -> str:
            attr, quote, value = m.group(1), m.group(2), m.group(3)
            if attr == "srcset":
                parts = []
                for part in value.split(","):
                    part = part.strip()
                    if not part:
                        continue
                    bits = part.split(None, 1)
                    bits[0] = proxy_url(bits[0])
                    parts.append(" ".join(bits))
                return f"{attr}={quote}{','.join(parts)}{quote}"
            return f"{attr}={quote}{proxy_url(value)}{quote}"

        html = re.sub(
            r"\b(src|href|action|data-src|poster|srcset)\s*=\s*([\"'])(.*?)\2",
            attr_repl,
            html,
            flags=re.I | re.S,
        )

        # 2) 内联 style 里的 url()
        html = re.sub(
            r"url\(\s*['\"]?(?!data:)([^)'\"]+)['\"]?\s*\)",
            lambda m: f"url('{proxy_url(m.group(1))}')",
            html,
            flags=re.I,
        )

        # 3) 注入 base 标签，让相对路径与表单提交都走代理
        #    🔴 亚马逊返回的 HTML 【没有 <head> 标签】（浏览器会隐式创建），
        #       所以必须注入到 <html> 之后；只匹配 <head> 会静默失败，
        #       导致相对路径解析错误、浏览器把 HTML 当 JS 加载（报 Unexpected token '<'）。
        base_tag = f'<base href="{PROXY_PREFIX}?u=https://www.amazon.com/">'
        if re.search(r"<html[^>]*>", html, re.I):
            html = re.sub(
                r"(<html[^>]*>)",
                lambda m: m.group(1) + base_tag,
                html,
                count=1,
                flags=re.I,
            )
        else:
            html = base_tag + html

        # 4) 去掉亚马逊自己的 CSP/防嵌入头（由我们控制响应头）
        html = re.sub(
            r'<meta[^>]+http-equiv=["\']?content-security-policy[^>]*>',
            "",
            html,
            flags=re.I,
        )

        return html

    @staticmethod
    def _extract_category_hint(url: str, title: str) -> Dict[str, Any]:
        """从 URL/标题里提取类目信息（用于「添加类目」按钮）。

        New Releases 的 URL 有两种形态：
        - ``/gp/new-releases/<slug>/<node_id>``   → 如 /pet-supplies/566910
        - ``/gp/new-releases/<node_id>``            → 部分子类只有一段
        """
        info: Dict[str, Any] = {}
        m = re.search(r"/gp/new-releases/([^/?#]+(?:/[^/?#]+)?)", url or "")
        if m:
            path = m.group(1).rstrip("/")
            info["path"] = path
            parts = [p for p in path.split("/") if p]
            if len(parts) >= 2:
                info["slug"] = parts[0]
                info["node_id"] = parts[-1]
            elif parts:
                info["slug"] = parts[0]
                info["node_id"] = parts[0]
        t = title or ""
        if "New Releases in" in t:
            name = t.split("New Releases in", 1)[1].split("|")[0].strip()
            if name and name != "undefined":
                info["category_name"] = name
        return info

    # ---------------- 资源代理 ----------------

    def fetch_resource(self, url: str) -> tuple:
        """代理请求外部资源（图片/脚本/样式），回传 (内容, content-type)。"""
        import httpx

        url = self._normalize_url(url)
        if "amazon.com" not in url:
            # 非亚马逊资源直接拒绝，避免变成开放代理
            raise RuntimeError("仅允许代理 amazon.com 资源")

        try:
            resp = httpx.get(
                url,
                timeout=20,
                follow_redirects=True,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/141.0.0.0 Safari/537.36"
                    ),
                    "Accept-Language": "en-US,en;q=0.9",
                    "Referer": "https://www.amazon.com/",
                },
            )
            ctype = resp.headers.get("content-type", "application/octet-stream")
            return resp.content, ctype
        except Exception as exc:
            raise RuntimeError(f"资源代理失败：{exc}") from exc

    # ---------------- 状态 ----------------

    def state(self) -> BrowserPage:
        return self._state

    def close(self) -> None:
        """关闭浏览器资源。"""
        with self._lock:
            try:
                if self._tab is not None:
                    self._tab.close()
            except Exception:
                pass
            try:
                if self._context is not None:
                    self._context.close()
                if self._browser is not None:
                    self._browser.close()
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
            self._tab = None
            self._page = None
            self._context = None
            self._browser = None
            self._pw = None


def _quote(text: str) -> str:
    """URL 编码（用 quote 而非 urlencode，避免空格变 +）。"""
    from urllib.parse import quote

    return quote(text, safe="")


# 全局服务实例
browser_service = BrowserService()
