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

from typing import Any, Dict, List, Optional

from app.core.antiban import CaptchaDetected, guard
from app.core.config import config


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

    def _headless_collector(self):
        if self._headless is None:
            from app.collectors.headless import HeadlessCollector

            self._headless = HeadlessCollector(
                headless=bool(config.get("system", "headless", default=True))
            )
        return self._headless

    def close(self) -> None:
        """释放后端资源。"""
        if self._headless is not None:
            self._headless.close()
            self._headless = None

    def available(self) -> bool:
        """当前模式下是否可抓取。"""
        if self._use_cdp():
            return self._cdp_collector().check_ready()
        return True  # 无头模式自带浏览器，始终可用

    # ---------- 抓取 ----------

    def fetch(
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

        payload = self._headless_collector().fetch(
            category, hard_wait=hard_wait, max_tries=max_tries
        )
        if payload.get("reason") == "captcha":
            until = guard.trigger_cooldown("无头模式检测到验证码/机器人校验")
            raise CaptchaDetected(
                f"检测到验证码/机器人校验，已熔断冷却至 {until:%Y-%m-%d %H:%M}"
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

    def active_mode(self) -> str:
        """返回本次实际使用的模式标识。"""
        return "cdp" if self._use_cdp() else "headless"
