"""亚马逊区域设置：把站点锁定到美国站 / 美元。

🔴 核心问题：亚马逊按【配送邮编】决定展示哪个地区的站点与币种。
   无头浏览器没有真实用户的配送信息时，会按出口 IP 判定为中国区，
   榜单价格显示成 ``CNY 533.40``（人民币）而不是 ``$79.99``，
   抓回来的价格字段全部对不上（正则匹配不到 ``$`` 开头就是 None）。

   参考项目的做法同样是显式设置区域 —— 端口邮编决定了请求发到哪个站点。

解决：访问首页 → 打开配送弹窗 → 填美国邮编 → 应用；
并配合 ``i18n-prefs=USD`` cookie 兜底。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

logger = logging.getLogger("amzpilot")

# 美国邮编 cookie 与设置入口
DEFAULT_US_ZIPCODE = "10001"


def us_cookies() -> Dict[str, str]:
    """返回锁定美国站所需的 cookie。"""
    return {
        "i18n-prefs": "USD",
        "lc-main": "en_US",
        "sp-cdn": "L5Z9:US",
    }


async def apply_us_cookies(context: Any) -> None:
    """给浏览器上下文注入美国站 cookie。"""
    try:
        await context.add_cookies(
            [
                {
                    "name": name,
                    "value": value,
                    "domain": ".amazon.com",
                    "path": "/",
                }
                for name, value in us_cookies().items()
            ]
        )
    except Exception as exc:
        logger.debug("[region] 注入 cookie 失败：%s", exc)


async def set_us_delivery(page: Any, zipcode: str = DEFAULT_US_ZIPCODE) -> bool:
    """用美国邮编设置配送地址，把站点锁定在 amazon.com / 美元。

    流程：点击配送地址入口 → 填邮编 → 提交 → 应用。

    Args:
        page: Playwright 页面。
        zipcode: 美国邮编。

    Returns:
        是否成功设置（失败不抛异常 —— 采集仍可继续，只是价格可能是当地货币）。
    """
    try:
        # 配送地址入口
        btn = await page.query_selector(
            "#nav-global-location-popover-link, "
            "#nav-global-location .nav-line-2, "
            "a[data-csa-c-action='nav-global-location']"
        )
        if btn is None:
            logger.debug("[region] 未找到配送地址入口")
            return False

        await btn.click()
        await asyncio.sleep(2.5)

        # 邮编输入框
        zip_input = await page.query_selector(
            "#GLUXZipUpdateInput, "
            "input[autocomplete='postal-code'], "
            "input[name='GLUXZipUpdate']"
        )
        if zip_input is None:
            logger.debug("[region] 未找到邮编输入框")
            return False

        await zip_input.fill("")
        await zip_input.type(zipcode, delay=80)
        await asyncio.sleep(1.2)

        # 提交
        apply_btn = await page.query_selector(
            "#GLUXZipUpdate input[type='submit'], "
            "input[aria-label='Apply']"
        )
        if apply_btn is not None:
            await apply_btn.click()
        else:
            await zip_input.press("Enter")
        await asyncio.sleep(3)

        # 应用地址
        for label in ("Apply", "应用"):
            try:
                await page.get_by_role("button", name=label).first.click(timeout=4000)
                await asyncio.sleep(2)
                break
            except Exception:
                continue

        logger.info("[region] 已设置美国配送邮编 %s", zipcode)
        return True
    except Exception as exc:
        logger.debug("[region] 设置配送地址失败：%s", exc)
        return False


async def ensure_us_region(page: Any, zipcode: str = DEFAULT_US_ZIPCODE) -> bool:
    """确保页面处于美国站。

    先访问首页触发区域判定，再设置邮编。

    Args:
        page: Playwright 页面。
        zipcode: 美国邮编。

    Returns:
        是否成功。
    """
    try:
        await page.goto(
            "https://www.amazon.com/",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        await asyncio.sleep(2.5)
        return await set_us_delivery(page, zipcode)
    except Exception as exc:
        logger.debug("[region] 初始化美国区域失败：%s", exc)
        return False
