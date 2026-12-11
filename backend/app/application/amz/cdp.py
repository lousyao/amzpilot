"""通过本机 Chrome 的 CDP 通道抓取 Amazon 详情页。

httpx 直连 ``/dp/`` 在实测中频繁命中验证码；用户已登录的 Chrome 会话更稳。
这里遵守三条风控约束：

- 全局串行：同一时刻只开一个标签页；
- 页面加载完成后额外等待 3 秒，避免「加载完但内容还没渲染完」；
- 读完立即关闭标签页，不污染用户正在用的页面。
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Optional
from urllib.parse import quote

import httpx

from app.runtime.log import logger

_LOCK = asyncio.Lock()
_CONNECT_TIMEOUT = 15
_READ_WAIT_SECONDS = 3.0


def cdp_base_url() -> str:
    """CDP 入口地址，可用环境变量 AMZ_CDP_URL 覆盖。"""
    return (os.getenv("AMZ_CDP_URL") or "http://127.0.0.1:9222").rstrip("/")


def _evaluate(ws, expression: str) -> Optional[str]:
    ws.send(
        json.dumps(
            {
                "id": 1,
                "method": "Runtime.evaluate",
                "params": {"expression": expression, "returnByValue": True},
            }
        )
    )
    while True:
        message = json.loads(ws.recv())
        if message.get("id") == 1:
            result = message.get("result", {})
            if "exceptionDetails" in result:
                return None
            return result.get("result", {}).get("value")
        if message.get("method") == "Inspector.detached":
            return None


_READY_EXPR = """(() => {
  const ready = document.readyState === 'complete';
  const title = !!document.querySelector('#productTitle');
  const blocks = !!document.querySelector('#prodDetails, #detailBullets_feature_div, table.prodDetTable, #productDetails_techSpec_section_1, #productOverview_feature_div');
  return [ready, title, blocks].join(',');
})()"""

_SCROLL_EXPR = """(() => {
  window.scrollTo(0, document.body.scrollHeight * 0.45);
  return 1;
})()"""

_SCROLL_BOTTOM_EXPR = """(() => {
  window.scrollTo(0, document.body.scrollHeight);
  return 1;
})()"""


def _wait_loaded(ws, timeout: float, wait_seconds: float) -> bool:
    """等页面真正渲染出详情块，再多等 ``wait_seconds`` 秒才交给调用方读取。

    判定条件是 readyState=complete、``#productTitle``、属性表/详情块同时存在；
    等待期间顺带滚屏，触发属性表和销量区的懒加载——只等 readyState 会读到半张空壳。
    """
    import time as _time

    deadline = _time.time() + timeout
    ready = False
    scroll_phase = 0
    while _time.time() < deadline:
        state = _evaluate(ws, _READY_EXPR) or ""
        if state == "true,true,true":
            ready = True
            break
        if scroll_phase == 0:
            _evaluate(ws, _SCROLL_EXPR)
        elif scroll_phase == 6:
            _evaluate(ws, _SCROLL_BOTTOM_EXPR)
        scroll_phase += 1
        _time.sleep(0.6)
    if ready:
        _time.sleep(max(0.0, wait_seconds))
    return ready


def _fetch_sync(url: str, wait_seconds: float, timeout: float, base: str) -> str:
    """同步实现：新开标签页 → 等加载 → 再等渲染 → 取 HTML → 关标签页。"""
    import websocket

    with httpx.Client(timeout=_CONNECT_TIMEOUT) as client:
        version = client.get(f"{base}/json/version")
        if version.status_code != 200:
            raise RuntimeError("CDP 不可用，未连接本机 Chrome 调试端口")
        target = client.put(f"{base}/json/new?{quote(url, safe=':/?=&%')}").json()
    tab_id = target.get("id")
    ws_url = target.get("webSocketDebuggerUrl")
    if not tab_id or not ws_url:
        raise RuntimeError("CDP 未返回新标签页")

    ws = websocket.create_connection(ws_url, timeout=timeout)
    try:
        if not _wait_loaded(ws, timeout, wait_seconds):
            raise RuntimeError("详情页加载超时")
        html = _evaluate(ws, "document.documentElement.outerHTML") or ""
        # 偶尔会先给出中间页（继续浏览/登录提示），重载一次再读。
        if "productTitle" not in html:
            _evaluate(ws, "location.reload()")
            if not _wait_loaded(ws, timeout, max(wait_seconds, 5.0)):
                raise RuntimeError("详情页重载超时")
            html = _evaluate(ws, "document.documentElement.outerHTML") or ""
        if not html:
            raise RuntimeError("CDP 读取页面内容为空")
        return html
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            with httpx.Client(timeout=_CONNECT_TIMEOUT) as client:
                client.get(f"{base}/json/close/{tab_id}")
        except Exception:  # noqa: BLE001
            pass


async def fetch_html(
    url: str,
    wait_seconds: float = _READ_WAIT_SECONDS,
    timeout: float = 60.0,
    base_url: Optional[str] = None,
) -> str:
    """异步入口：全局串行，避免多个标签页并发触发风控。

    :param base_url: 站点里配置的 CDP 入口；为空时用 ``AMZ_CDP_URL`` 或默认 9222
    """
    base = (base_url or cdp_base_url()).rstrip("/")
    async with _LOCK:
        logger.info(f"[amz-cdp] 打开详情页：{url}")
        return await asyncio.to_thread(_fetch_sync, url, wait_seconds, timeout, base)
