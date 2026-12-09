"""采集器工厂：统一接口，默认走无头浏览器。

🔴 2026-12-08 用户明确纠正：**正式产品不依赖外部浏览器**。
   CDP（接管本机已装 Chrome）只是开发调试用的可选项，不是运行依赖 ——
   目标设备上用户可能根本没装 Chrome，采集必须靠随包分发的 Chromium 内核跑起来。

   所以默认路径永远是【无头浏览器】。

浏览器模式（system.browser_mode）：
- ``headless``（默认）：自带内核的无头浏览器，产品正式运行路径
- ``cdp``：接管本机已登录的 Chrome —— 仅开发调试用，风控更友好但要求本机装 Chrome

两种模式返回的数据结构完全一致，上层服务无需区分。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.core.antiban import CaptchaDetected, guard
from app.core.config import config

logger = logging.getLogger("amzpilot")


class UnifiedCollector:
    """统一采集器：屏蔽 CDP / 无头两种后端的差异。"""

    def __init__(self, mode: Optional[str] = None) -> None:
        self.mode = (
            mode or config.get("system", "browser_mode", default="headless") or "headless"
        )
        self._cdp = None
        self._headless = None

    # ---------- 后端选择 ----------

    def _use_cdp(self) -> bool:
        """判断本次是否走 CDP。

        🔴 只有显式设置 ``browser_mode=cdp`` 才走 —— 那是开发调试用的开关。
        产品默认必须是自带内核的无头浏览器，否则用户没装 Chrome 就完全没法用。
        """
        if self.mode != "cdp":
            return False
        from app.collectors.cdp import ChromeClient

        host = config.get("system", "cdp_host", default="127.0.0.1")
        port = int(config.get("system", "cdp_port", default=9222) or 9222)
        return ChromeClient(host, port).available()

    def _cdp_collector(self):
        if self._cdp is None:
            from app.collectors.newreleases import NewReleasesCollector

            host = config.get("system", "cdp_host", default="127.0.0.1")
            port = int(config.get("system", "cdp_port", default=9222) or 9222)
            from app.collectors.cdp import ChromeClient

            self._cdp = NewReleasesCollector(ChromeClient(host, port))
        return self._cdp

    # 🔴 不再保留独立的 HeadlessCollector 实例 ——
    #    那会自己 launch 一个浏览器，撞 Chromium 的 user-data-dir 进程锁。
    #    无头模式统一走全局 browser_runtime 的持久化 context。

    async def _headless_fetch(
        self,
        category: Dict[str, Any],
        hard_wait: Optional[int] = None,
        max_tries: Optional[int] = None,
    ) -> Dict[str, Any]:
        """无头模式抓取（复用全局浏览器运行时）。

        与「浏览商品」共用同一个 context → cookie / 登录态互通：
        后台采集撞到人机验证时，用户在浏览商品页人工过验证后，
        后台采集立即复用该登录态继续工作。

        🔴 价格的异步渲染问题：亚马逊的价格元素比卡片 DOM 晚一拍，
           首屏抽取时可能拿不到价格（实测同一页面两次抓结果不同）。
           所以判定「多数商品有价格」才算渲染完成，否则再等一轮重取。

        🔴 所有等待都用 ``await asyncio.sleep``：
           用 ``time.sleep`` 会【阻塞整个 event loop】——
           后端所有接口（包括前端轮询）会被卡住几十秒。
        """
        from app.collectors.newreleases import EXTRACT_JS
        from app.core.browser_runtime import browser_runtime

        system = config.get("system", default={}) or {}
        wait = hard_wait if hard_wait is not None else int(system.get("nav_hard_wait", 22))
        tries = max_tries if max_tries is not None else int(system.get("poll_max", 15))
        interval = int(system.get("poll_interval", 6))

        url = category["url"]
        guard.check_budget()

        # 🔴 本协程整体运行在浏览器运行时的常驻 loop 内
        #    （由 fetch() 用 submit() 投递进来），
        #    所以页面创建与后续 goto/evaluate 都在同一个 loop —— 跨 loop 会崩。
        page = await browser_runtime._new_page()
        try:
            # 🔴 先锁定美国站 —— 无头浏览器没有配送信息时会被判为中国区，
            #    价格显示成 CNY（正则匹配不到 $ 开头 → 字段全空）。
            #    这不是可选步骤：不设区域抓回来的价格全部不可用。
            zipcode = str(system.get("us_zipcode") or "10001")
            from app.core.region import apply_us_cookies, ensure_us_region

            try:
                await apply_us_cookies(page.context)
            except Exception:
                pass
            await ensure_us_region(page, zipcode)

            # 设置区域可能触发页面跳转，等它稳定再进榜单页
            await asyncio.sleep(2)
            for attempt in range(3):
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=90000)
                    break
                except Exception as exc:
                    if attempt == 2:
                        raise
                    logger.debug("[collector] 打开榜单页重试：%s", exc)
                    await asyncio.sleep(3)
            await asyncio.sleep(wait)

            # 🔴 先等榜单容器渲染出来。
            #    亚马逊榜单页是客户端渲染：DOMContentLoaded 后 #zg-right-col
            #    可能还不存在（实测报 no-root），此时就抽取必然拿不到商品。
            # 用简单选择器避免转义地狱：只判断榜单容器是否出现。
            ready_js = "!!document.querySelector('#zg-right-col')"
            for _ in range(tries):
                if await page.evaluate(ready_js):
                    break
                await asyncio.sleep(3)

            # 滚动触发懒加载（榜单卡片与插件面板都是懒加载）
            for _ in range(3):
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(2.5)
            await page.evaluate("window.scrollTo(0, 0)")
            await asyncio.sleep(1.5)

            payload = None
            for _ in range(tries):
                payload = await page.evaluate(EXTRACT_JS)
                if isinstance(payload, dict) and payload.get("ok"):
                    break
                if isinstance(payload, dict) and payload.get("reason") == "captcha":
                    return payload
                await asyncio.sleep(interval)

            # 价格渲染等待：多数商品有价格才算渲染完成
            if isinstance(payload, dict) and payload.get("ok"):
                for _ in range(3):
                    items = payload.get("items") or []
                    with_price = sum(1 for i in items if i.get("price") is not None)
                    if not items or with_price >= len(items) * 0.8:
                        break
                    await asyncio.sleep(4)
                    await page.evaluate("window.scrollTo(0, 0)")
                    await asyncio.sleep(1)
                    again = await page.evaluate(EXTRACT_JS)
                    if isinstance(again, dict) and again.get("ok"):
                        payload = again

            if not payload:
                raise RuntimeError(f"页面未就绪：{url}")
            if not payload.get("ok"):
                if payload.get("reason") == "no-cards":
                    from app.core.antiban import EmptyRanking

                    raise EmptyRanking(f"该类目暂无 New Releases 榜单：{url}")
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

    def close(self) -> None:
        """释放后端资源。

        🔴 无头模式的浏览器是全局共享的，这里【不能】关闭它 ——
           关掉会导致正在跑的采集报 "Target page closed"。
           真正的关闭由 ``browser_runtime.close()`` 在进程退出时负责。
        """
        self._headless = None

    def available(self) -> bool:
        """当前模式下是否可抓取。"""
        if self._use_cdp():
            return self._cdp_collector().check_ready()
        return True  # 无头模式自带浏览器，始终可用

    # ---------- 抓取 ----------

    async def fetch(
        self,
        category: Dict[str, Any],
        hard_wait: Optional[int] = None,
        max_tries: Optional[int] = None,
    ) -> Any:
        """抓取单个类目。

        Returns:
            :class:`~app.collectors.newreleases.ScrapeResult` 对象。

        Raises:
            CaptchaDetected: 命中验证码。
            RuntimeError: 页面未就绪或浏览器不可用。
        """
        if self._use_cdp():
            return self._cdp_collector().fetch(
                category, hard_wait=hard_wait, max_tries=max_tries
            )

        # 无头模式：把原始 payload 转成与 CDP 一致的 ScrapeResult
        from app.collectors.newreleases import ScrapeResult, ScrapedItem

        # 🔴 统一走 _headless_fetch（复用全局浏览器运行时，与「浏览商品」共享登录态）。
        #    不要再退回旧的 _headless_collector —— 那是独立实例，行为与全局运行时
        #    不一致，曾出现 price 间歇性为 None 的问题。
        payload = await self._headless_fetch(
            category, hard_wait=hard_wait, max_tries=max_tries
        )
        if payload.get("reason") == "captcha":
            until = guard.trigger_cooldown("无头模式检测到验证码/机器人校验")
            raise CaptchaDetected(
                f"检测到验证码/机器人校验，已熔断冷却至 {until:%Y-%m-%d %H:%M}"
            )
        if not payload.get("ok"):
            # 亚马逊此类目没有 New Releases 榜单（页面返回空列表），不是抓取失败
            if payload.get("reason") == "no-cards":
                from app.core.antiban import EmptyRanking

                raise EmptyRanking(
                    f"该类目暂无 New Releases 榜单：{category.get('url', '')}"
                )
            raise RuntimeError(
                f"页面未渲染出榜单商品（reason={payload.get('reason')}）：{category.get('url', '')}"
            )

        items = [
            ScrapedItem(
                asin=raw["asin"],
                rank=raw.get("rank"),
                title=raw.get("title", "") or "",
                price=raw.get("price"),
                stars=raw.get("stars"),
                reviews=raw.get("reviews"),
                image=raw.get("image"),
                url=raw.get("url", "") or "",
                brand=raw.get("brand", "") or "",
                seller=raw.get("seller", "") or "",
                fba_fee=raw.get("fbaFee"),
                street_date=raw.get("streetDate", "") or "",
                listed_days=raw.get("listedDays"),
                bsr=raw.get("bsr"),
                sales_30d=raw.get("sales30d"),
                sales_30d_child=raw.get("sales30dChild"),
                revenue_30d=raw.get("revenue30d"),
                variants=raw.get("variants"),
                organic_terms=raw.get("organicTerms"),
            )
            for raw in payload.get("items", [])
            if raw.get("asin")
        ]
        return ScrapeResult(
            category_id=category["id"],
            url=payload.get("url", category["url"]),
            page_title=payload.get("pageTitle", ""),
            category_name=payload.get("categoryName") or category.get("name", ""),
            items=items,
            stats={"mode": "headless"},
        )

    def fetch_sync(
        self,
        category: Dict[str, Any],
        hard_wait: Optional[int] = None,
        max_tries: Optional[int] = None,
    ) -> Any:
        """同步抓取（供后台线程调用）。

        🔴 必须在【浏览器运行时的常驻 loop】里执行整个抓取流程 ——
           Playwright 的页面对象绑定创建它的 loop，跨 loop 使用会报
           "Connection closed while reading from the driver"。
           所以这里把协程投递过去，而不是就地 asyncio.run。
        """
        if self._use_cdp():
            return self._cdp_collector().fetch(
                category, hard_wait=hard_wait, max_tries=max_tries
            )

        from app.core.browser_runtime import browser_runtime

        if not browser_runtime.ensure_browser():
            raise RuntimeError(
                browser_runtime.status().get("error") or "浏览器不可用"
            )
        return browser_runtime.submit(
            lambda: self.fetch(category, hard_wait=hard_wait, max_tries=max_tries),
            timeout=300,
        )

    def active_mode(self) -> str:
        """返回本次实际使用的模式标识。"""
        return "cdp" if self._use_cdp() else "headless"
