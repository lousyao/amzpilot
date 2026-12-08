"""无头浏览器采集器（Playwright Chromium）—— 全局运行时的薄封装。

🔴 架构定位（2026-12-08 重构）：
   本模块**不再自己 launch 浏览器**。全应用只有一个浏览器进程，
   由 ``app.core.browser_runtime`` 持有（常驻 event loop + 持久化 context）。
   本模块只提供面向「人」的高层操作（交互式登录、登录态固化），
   供 ``scripts/login.py`` 等离线工具使用。

🔴 为什么不能自己 launch：
   Chromium 的 user-data-dir 有【进程锁】，同一目录被两个进程同时 launch
   会直接启动失败；而且 sync Playwright 的页面对象绑定创建它的线程，
   跨线程使用报 "Connection closed while reading from the driver"。

两种浏览器模式的关系：
- **CDP 模式**（``app.collectors.cdp``）：接管本机已登录的 Chrome，仅开发调试。
- **无头模式**（本模块 / ``browser_runtime``）：自带 Chromium 内核，可打包分发
  到其他设备运行，不依赖外部浏览器。无头环境天然比真实浏览器更容易被识别，
  因此必须做反检测处理。

反检测要点：
1. 抹掉 ``navigator.webdriver`` 等自动化痕迹
2. 伪造 ``chrome`` 运行时对象与 ``plugins`` / ``languages``
3. 使用真实 Chrome 的 UA 字符串
4. 固定 ``Accept-Language`` 与时区，避免地域特征矛盾
5. 复用持久化 user-data-dir，保留 cookie 与本地存储
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, Dict, Optional

logger = logging.getLogger("amzpilot")

from app.core.antiban import guard
from app.core.config import DATA_DIR, config

# 真实 Chrome UA（与本机 Chrome 141 版本族一致，避免版本矛盾）
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10; Win64; x64) AppleWebKit/537.36 "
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
    """基于全局浏览器运行时的无头采集器（面向离线工具的高层封装）。"""

    def __init__(self, headless: bool = True) -> None:
        self.headless = headless
        self._pw = None
        self._browser = None
        self._context = None

    # ---------- 生命周期 ----------

    def _ensure_browser(self) -> None:
        """确保浏览器可用（借用全局运行时，不新建浏览器进程）。"""
        if self._context is not None:
            return

        from app.core.browser_runtime import browser_runtime

        if not browser_runtime.ensure_browser():
            raise RuntimeError(browser_runtime.status().get("error") or "浏览器不可用")

        # 🔴 借用全局 context（绝不自己 launch：同 user-data-dir 会撞进程锁）
        self._context = browser_runtime.submit(browser_runtime._get_context, timeout=120)
        self._pw = browser_runtime._pw
        self._browser = browser_runtime._browser
        if self._context is None:
            raise RuntimeError("浏览器上下文不可用")
        return

    def save_storage_state(self) -> None:
        """保存登录态（cookie/localStorage），下次启动可复用。

        🔴 持久化 context 本身就把 cookie 写进 user-data-dir，
           这里是额外导出一份 JSON，方便排查与迁移。
        """
        if self._context is None:
            return
        try:
            from app.core.browser_runtime import browser_runtime

            async def _save() -> None:
                try:
                    await self._context.storage_state(
                        path=str(DATA_DIR / "storage_state.json")
                    )
                except Exception:
                    pass

            browser_runtime.submit(_save, timeout=30)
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

    def _set_us_delivery(self, page) -> bool:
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

        🔴 本方法保留给离线脚本用；在线服务请走
           ``app.collectors.factory.UnifiedCollector.fetch_sync``。

        Args:
            category: 类目配置（需含 url）。
            hard_wait: 导航后硬等待秒数。
            max_tries: 轮询最大次数。

        Returns:
            与 CDP 采集器同构的字典：``items`` / ``pageTitle`` /
            ``categoryName`` / ``url`` / ``ok``。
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

        from app.core.browser_runtime import browser_runtime

        async def _run() -> Dict[str, Any]:
            page = await browser_runtime._new_page()
            try:
                # 🔴 先访问美国站首页：亚马逊据此判定配送区域并设置币种。
                try:
                    await page.goto(
                        "https://www.amazon.com/",
                        wait_until="domcontentloaded",
                        timeout=60000,
                    )
                    await asyncio.sleep(3 + random.uniform(0, 2))
                except Exception:
                    pass  # 首页失败不阻断，继续抓榜单

                await page.goto(url, wait_until="domcontentloaded", timeout=90000)
                await asyncio.sleep(wait + random.uniform(0, 4))

                payload = await page.evaluate(EXTRACT_JS)

                # 装了插件才滚动促渲染（插件面板懒加载）；没装则跳过，保证基础版速度
                if isinstance(payload, dict) and payload.get("hasExtension"):
                    for _ in range(3):
                        await page.evaluate(
                            "window.scrollTo(0, document.body.scrollHeight)"
                        )
                        await asyncio.sleep(2.5)
                    await page.evaluate("window.scrollTo(0, 0)")
                    await asyncio.sleep(1.5)

                for _ in range(tries):
                    if isinstance(payload, dict) and payload.get("ok"):
                        break
                    if isinstance(payload, dict) and payload.get("reason") == "captcha":
                        raise RuntimeError("captcha")
                    await asyncio.sleep(interval)
                    payload = await page.evaluate(EXTRACT_JS)

                if not payload:
                    raise RuntimeError(f"页面未就绪：{url}")
                if payload.get("reason") == "captcha":
                    raise RuntimeError("captcha")
                if payload.get("reason") == "js-error":
                    raise RuntimeError(
                        f"页面抽取脚本异常：{payload.get('detail', '')}"
                    )
                if not payload.get("ok"):
                    raise RuntimeError(
                        f"页面未渲染出榜单商品（reason={payload.get('reason')}）：{url}"
                    )

                guard.consume(1)
                guard.mark_category_fetched(category["id"])
                return payload
            finally:
                try:
                    await page.close()
                except Exception:
                    pass

        result = browser_runtime.submit(_run, timeout=300)
        self.save_storage_state()
        return result

    def login(self, timeout_minutes: int = 10) -> bool:
        """交互式登录：打开亚马逊登录页，人工完成验证后回车继续。

        用于把登录态固化到 storage_state.json，让无头模式也能拿到
        与真实浏览器一致的访问权限。
        """
        self._ensure_browser()
        assert self._context is not None

        from app.core.browser_runtime import browser_runtime

        async def _open() -> None:
            page = await browser_runtime._new_page()
            await page.goto(
                "https://www.amazon.com", wait_until="domcontentloaded", timeout=60000
            )

        print("\n" + "=" * 60)
        print("请在弹出的浏览器窗口中完成亚马逊登录（含验证码）。")
        print(f"完成后回到本窗口按回车继续（最多等待 {timeout_minutes} 分钟）…")
        print("=" * 60)
        try:
            browser_runtime.submit(_open, timeout=120)
            input("")
        except (EOFError, KeyboardInterrupt):
            pass
        self.save_storage_state()
        return True
