"""无头浏览器采集器（Playwright Chromium）。

本地 Chromium + 反检测指纹 + 持久化用户目录。
与 CDP 模式的关系：
- **CDP 模式**：接管本机已登录的 Chrome，登录态与指纹最真实，风控风险最低。
- **无头模式**：自带 Chromium，可打包分发到其他设备运行，不依赖外部浏览器。
  但无头环境天然比真实浏览器更容易被识别，因此必须做反检测处理。

两种模式共用同一套页面抽取逻辑（``newreleases.EXTRACT_JS``），
保证打包到其他设备后解析行为完全一致。

反检测要点：
1. 抹掉 ``navigator.webdriver`` 等自动化痕迹
2. 伪造 ``chrome`` 运行时对象与 ``plugins`` / ``languages``
3. 使用真实 Chrome 的 UA 字符串
4. 固定 ``Accept-Language`` 与时区，避免地域特征矛盾
5. 复用持久化 user-data-dir，保留 cookie 与本地存储
"""

from __future__ import annotations

import logging
import os
import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("amzpilot")

from app.core.config import DATA_DIR, config
from app.core.antiban import guard

# 持久化浏览器用户目录：放在数据目录内，打包后随 exe 一起可写
USER_DATA_DIR = DATA_DIR / "browser_profile"

# 🔴 打包环境下 Chromium 内核随 exe 分发在旁边的 browsers 目录，
#    必须通过 PLAYWRIGHT_BROWSERS_PATH 告诉 Playwright 去哪找。
def _setup_browser_path() -> None:
    """打包环境：定位随包分发的 Chromium 内核。"""
    import sys

    if not getattr(sys, "frozen", False):
        return
    from app.core.config import BASE_DIR

    for candidate in (BASE_DIR / "browsers", BASE_DIR / "AmzPilot 选品库_browser"):
        if candidate.exists():
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(candidate))
            return


_setup_browser_path()

# 真实 Chrome UA（与本机 Chrome 141 版本族一致，避免版本矛盾）
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
)

# 反检测脚本：在页面加载前注入，抹掉自动化特征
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


class HeadlessCollector:
    """基于 Playwright Chromium 的无头榜单采集器。"""

    def __init__(self, headless: bool = True) -> None:
        self.headless = headless
        self._pw = None
        self._browser = None
        self._context = None

    # ---------- 生命周期 ----------

    def _ensure_browser(self) -> None:
        """确保浏览器可用。

        🔴 复用全局浏览器运行时（``app.core.browser_runtime``）——
           这样「浏览商品」页与后台采集共享同一个 context，cookie / 登录态互通。
           后台采集撞到人机验证时，用户在浏览商品页手动过验证后，后台立即可用。
        """
        if self._context is not None:
            return

        from app.core.browser_runtime import browser_runtime

        system = config.get("system", default={}) or {}
        if not browser_runtime.ensure():
            raise RuntimeError(browser_runtime.status().get("error") or "浏览器不可用")

        # 直接借用全局实例的 context / browser / pw
        self._pw = browser_runtime._pw
        self._browser = browser_runtime._browser
        self._context = browser_runtime._context
        if self._context is None:
            raise RuntimeError("浏览器上下文不可用")
        return

        from playwright.sync_api import sync_playwright  # noqa: F811  （以下为旧实现，保留参考）

        launch_args: Dict[str, Any] = {
            "headless": self.headless,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--disable-features=IsolateOrigins,site-per-process",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--window-size=1440,900",
            ],
        }

        # 🔴 内核来源优先级：
        #    ① 用户指定的系统 Chrome 路径（配置项 chrome_path）
        #    ② 随包部署 / 自动部署的 Chromium（app/core/runtime.py 定位）
        #    ③ 都没有 → 自动下载部署（首次运行时发生，用户无需手动操作）
        #    ④ 兜底：Playwright 自带内核（需 channel 指定，否则会去找
        #       未下载的 chrome-headless-shell）
        chrome_path = (system.get("chrome_path") or "").strip()
        if chrome_path and Path(chrome_path).exists():
            launch_args["executable_path"] = chrome_path
        else:
            from app.core.runtime import browser_executable, setup_playwright_path

            setup_playwright_path()
            local_exe = browser_executable()
            if local_exe and local_exe.exists():
                launch_args["executable_path"] = str(local_exe)
            else:
                # 没有内核 → 自动下载部署（首启自动准备环境）
                logger.info("[headless] 未找到浏览器内核，开始自动部署…")
                try:
                    from app.core.runtime import deploy_browser
                    from app.services.updater import REPO_SLUG

                    result = deploy_browser(REPO_SLUG)
                    if result.get("ok"):
                        local_exe = browser_executable()
                        if local_exe:
                            launch_args["executable_path"] = str(local_exe)
                    else:
                        logger.warning("[headless] 内核部署失败：%s", result.get("message"))
                except Exception as exc:
                    logger.warning("[headless] 内核自动部署异常：%s", exc)

            if "executable_path" not in launch_args:
                # 最后兜底：Playwright 自带内核（需显式指定 channel）
                launch_args["channel"] = "chromium"

        self._browser = self._pw.chromium.launch(**launch_args)
        self._context = self._browser.new_context(
            user_agent=DEFAULT_UA,
            locale="en-US",
            timezone_id="America/Los_Angeles",
            viewport={"width": 1440, "height": 900},
            device_scale_factor=1,
            extra_http_headers={
                "Accept-Language": "en-US,en;q=0.9",
                "Accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,"
                    "image/avif,image/webp,*/*;q=0.8"
                ),
            },
            # 🔴 强制美国站：亚马逊会按出口 IP 自动跳中国站并把价格显示成 CNY。
            #    这里预设美国邮编的配送 cookie，确保抓到的是 amazon.com 的美元价格。
            storage_state=(
                str(DATA_DIR / "storage_state.json")
                if (DATA_DIR / "storage_state.json").exists()
                else None
            ),
        )
        self._context.add_init_script(STEALTH_JS)

        # 注入美国配送地址（Amazon 用它决定站点与币种）
        self._context.add_cookies(
            [
                {
                    "name": "i18n-prefs",
                    "value": "USD",
                    "domain": ".amazon.com",
                    "path": "/",
                },
                {
                    "name": "session-id",
                    "value": "134-0000000-0000000",
                    "domain": ".amazon.com",
                    "path": "/",
                },
                {
                    "name": "lc-main",
                    "value": "en_US",
                    "domain": ".amazon.com",
                    "path": "/",
                },
            ]
        )

    def save_storage_state(self) -> None:
        """保存登录态（cookie/localStorage），下次启动可复用。"""
        if self._context is None:
            return
        try:
            self._context.storage_state(path=str(DATA_DIR / "storage_state.json"))
        except Exception:
            pass

    def close(self) -> None:
        """解除对全局浏览器的引用。

        🔴 不真正关闭浏览器 —— 它是全局共享的，浏览商品页还在用。
           真正关闭由 ``browser_runtime.close()`` 负责（进程退出时）。
        """
        self._context = None
        self._browser = None
        self._pw = None

    # ---------- 抓取 ----------

    @staticmethod
    def _set_us_delivery(page) -> bool:
        """用美国邮编设置配送地址，把站点锁定在 amazon.com / 美元。

        🔴 亚马逊按【配送邮编】决定展示哪个地区的站点与币种。
           没有美国邮编时，亚马逊会按出口 IP 判定为中国区，
           榜单价格显示成 CNY，抓回来的数据全部不可用。

        流程：点击配送地址 → 填邮编 → 提交 → 应用。
        """
        system = config.get("system", default={}) or {}
        zipcode = str(system.get("us_zipcode") or "10001").strip()

        try:
            # 配送地址入口：优先找 a-button 的 aria-label，其次找 #nav-global-location
            btn = page.query_selector(
                "#nav-global-location-popover-link, "
                "#nav-global-location .nav-line-2, "
                "a[data-csa-c-action='nav-global-location']"
            )
            if btn is None:
                # 备用：直接写 cookie
                page.context.add_cookies(
                    [
                        {
                            "name": "ubid-main",
                            "value": "134-0000000-0000000",
                            "domain": ".amazon.com",
                            "path": "/",
                        },
                        {
                            "name": "i18n-prefs",
                            "value": "USD",
                            "domain": ".amazon.com",
                            "path": "/",
                        },
                    ]
                )
                return False

            btn.click()
            time.sleep(2.5)

            # 弹窗里的邮编输入框
            zip_input = page.query_selector(
                "#GLUXZipUpdateInput, input[autocomplete='postal-code'], "
                "input[name='GLUXZipUpdate']"
            )
            if zip_input is None:
                return False

            zip_input.fill("")
            zip_input.type(zipcode, delay=80)
            time.sleep(1.2)

            # 提交邮编
            apply_btn = page.query_selector(
                "#GLUXZipUpdate input[type='submit'], "
                "span#GLUXZipUpdate input, "
                "input[aria-label='Apply']"
            )
            if apply_btn is not None:
                apply_btn.click()
            else:
                zip_input.press("Enter")
            time.sleep(3)

            # 应用地址（弹窗里会出现 "Apply" 按钮）
            for label in ("Apply", "应用"):
                try:
                    page.get_by_role("button", name=label).first.click(timeout=4000)
                    time.sleep(2)
                    break
                except Exception:
                    continue
            return True
        except Exception:
            return False

    def fetch(
        self,
        category: Dict[str, Any],
        hard_wait: Optional[int] = None,
        max_tries: Optional[int] = None,
    ) -> Dict[str, Any]:
        """抓取单个类目的 New Releases 榜单。

        Args:
            category: 类目配置（需含 url）。
            hard_wait: 导航后硬等待秒数。
            max_tries: 轮询最大次数。

        Returns:
            与 CDP 采集器同构的字典：``items`` / ``pageTitle`` /
            ``categoryName`` / ``url`` / ``ok``。

        Raises:
            RuntimeError: 页面未渲染出商品。
        """
        from app.collectors.newreleases import EXTRACT_JS

        system = config.get("system", default={}) or {}
        wait = hard_wait if hard_wait is not None else int(system.get("nav_hard_wait", 22))
        tries = max_tries if max_tries is not None else int(system.get("poll_max", 15))
        interval = int(system.get("poll_interval", 6))

        url = category["url"]
        guard.check_budget()

        self._ensure_browser()
        assert self._context is not None

        page = self._context.new_page()
        try:
            # 🔴 先访问美国站首页：亚马逊据此判定配送区域并设置币种。
            #    直接深链访问时可能按出口 IP 跳中国站（价格显示 CNY），
            #    先落地首页再进榜单可以拿到美元价格。
            try:
                page.goto(
                    "https://www.amazon.com/",
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
                time.sleep(3 + random.uniform(0, 2))
                self._set_us_delivery(page)
            except Exception:
                pass  # 首页失败不阻断，继续抓榜单

            page.goto(url, wait_until="domcontentloaded", timeout=90000)
            time.sleep(wait + random.uniform(0, 4))

            # 先取一次：据此判断是否装了卖家精灵插件
            payload = page.evaluate(EXTRACT_JS)

            # 装了插件才滚动促渲染（插件面板懒加载）；没装则跳过，保证基础版速度
            if isinstance(payload, dict) and payload.get("hasExtension"):
                for _ in range(3):
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    time.sleep(2.5)
                page.evaluate("window.scrollTo(0, 0)")
                time.sleep(1.5)

            # 轮询直到拿到商品
            for _ in range(tries):
                if isinstance(payload, dict) and payload.get("ok"):
                    break
                if isinstance(payload, dict) and payload.get("reason") == "captcha":
                    raise RuntimeError("captcha")
                time.sleep(interval)
                payload = page.evaluate(EXTRACT_JS)

            if not payload:
                raise RuntimeError(f"页面未就绪：{url}")
            if payload.get("reason") == "captcha":
                raise RuntimeError("captcha")
            if payload.get("reason") == "js-error":
                raise RuntimeError(f"页面抽取脚本异常：{payload.get('detail', '')}")
            if not payload.get("ok"):
                raise RuntimeError(
                    f"页面未渲染出榜单商品（reason={payload.get('reason')}）：{url}"
                )

            guard.consume(1)
            guard.mark_category_fetched(category["id"])
            self.save_storage_state()
            return payload
        finally:
            try:
                page.close()
            except Exception:
                pass

    def login(self, timeout_minutes: int = 10) -> bool:
        """交互式登录：打开亚马逊登录页，人工完成验证后回车继续。

        用于把登录态固化到 storage_state.json，让无头模式也能拿到
        与真实浏览器一致的访问权限。
        """
        self._ensure_browser()
        assert self._context is not None
        page = self._context.new_page()
        page.goto("https://www.amazon.com", wait_until="domcontentloaded", timeout=60000)
        print("\n" + "=" * 60)
        print("请在弹出的浏览器窗口中完成亚马逊登录（含验证码）。")
        print(f"完成后回到本窗口按回车继续（最多等待 {timeout_minutes} 分钟）…")
        print("=" * 60)
        try:
            input("")
        except (EOFError, KeyboardInterrupt):
            pass
        self.save_storage_state()
        try:
            page.close()
        except Exception:
            pass
        return True
