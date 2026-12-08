"""浏览器运行时：全局唯一的浏览器实例管理。

🔴 架构定位（2026-12-08 用户明确纠正）：
   **正式产品不依赖外部浏览器**。CDP（接管本机已装 Chrome）只是【开发调试】用的
   可选手段，不是运行依赖。目标设备上用户可能根本没装 Chrome，
   采集必须靠随包分发的 Chromium 内核跑起来。

   因此默认路径永远是【无头浏览器】。

🔴 浏览商品与后台采集共用同一个浏览器实例：
   两者用同一个 context → cookie / 登录态天然共享 →
   后台采集撞到人机验证时，用户在「浏览商品」页手动过验证，
   后台采集立即可用同一登录态继续工作，无需重新登录。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("amzpilot")

# 无头浏览器的默认 UA（保持与真实 Chrome 一致，减少被识别概率）
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
)

# 反检测脚本：抹掉自动化痕迹
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {
  get: () => [1, 2, 3, 4, 5].map(i => ({name: 'Chrome PDF Plugin'}))
});
window.chrome = window.chrome || {runtime: {}};
Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8});
Object.defineProperty(navigator, 'deviceMemory', {get: () => 8});
const origQuery = window.navigator.permissions && window.navigator.permissions.query;
if (origQuery) {
  window.navigator.permissions.query = (params) =>
    params.name === 'notifications'
      ? Promise.resolve({state: Notification.permission})
      : origQuery(params);
}
"""


class BrowserRuntime:
    """全局浏览器运行时（单例，线程安全）。

    对外提供：
    - ``page``：拿到一个页面用于浏览商品
    - ``new_page()``：新建页面（采集用）
    - ``context``：共享的浏览器上下文（cookie 共享的根源）
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._pw = None
        self._browser = None
        self._context = None
        self._available: Optional[bool] = None
        self._last_error = ""

    # ---------------- 生命周期 ----------------

    def ensure(self) -> bool:
        """确保浏览器已启动。返回是否可用。"""
        with self._lock:
            if self._context is not None:
                return True
            try:
                from playwright.sync_api import sync_playwright

                from app.core.runtime import browser_executable, setup_playwright_path

                setup_playwright_path()
                exe = browser_executable()
                if exe is None or not Path(exe).exists():
                    self._last_error = (
                        "浏览器内核未部署。首次使用请点「启动服务」自动下载，"
                        "或在系统参数里指定系统 Chrome 路径。"
                    )
                    self._available = False
                    return False

                self._pw = sync_playwright().start()
                self._browser = self._pw.chromium.launch(
                    headless=True,
                    executable_path=str(exe),
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--window-size=1440,900",
                    ],
                )
                self._context = self._browser.new_context(
                    user_agent=DEFAULT_UA,
                    locale="en-US",
                    timezone_id="America/Los_Angeles",
                    viewport={"width": 1440, "height": 900},
                    device_scale_factor=1,
                    extra_http_headers={
                        "Accept-Language": "en-US,en;q=0.9",
                    },
                )
                self._context.add_init_script(STEALTH_JS)
                logger.info("[browser] 无头浏览器已启动：%s", exe)
                self._available = True
                return True
            except Exception as exc:
                self._last_error = str(exc)
                self._available = False
                logger.warning("[browser] 启动失败：%s", exc)
                return False

    def close(self) -> None:
        """关闭浏览器。"""
        with self._lock:
            for closer in (
                getattr(self._context, "close", None),
                getattr(self._browser, "close", None),
                getattr(self._pw, "stop", None),
            ):
                if closer is None:
                    continue
                try:
                    closer()
                except Exception:
                    pass
            self._context = None
            self._browser = None
            self._pw = None
            self._available = None

    # ---------------- 使用 ----------------

    @property
    def context(self):
        """共享的浏览器上下文（cookie 共享的根源）。"""
        self.ensure()
        return self._context

    def new_page(self):
        """新建页面（采集用）。"""
        if not self.ensure():
            raise RuntimeError(self._last_error or "浏览器不可用")
        return self._context.new_page()

    def available(self) -> bool:
        """浏览器是否可用。"""
        return self.ensure()

    def status(self) -> Dict[str, Any]:
        """运行时状态（供前端展示）。"""
        from app.core.runtime import browser_executable

        exe = browser_executable()
        return {
            "available": bool(self._available),
            "running": self._context is not None,
            "executable": str(exe) if exe else "",
            "error": self._last_error,
        }


# 全局实例
browser_runtime = BrowserRuntime()
