"""CDP 客户端：接管本机已登录的真实 Chrome。

为什么不自己起无头浏览器：
- 无头浏览器指纹易被亚马逊识别（navigator.webdriver、TLS/JA3 指纹、行为模式）。
- 复用真实 Chrome 意味着携带真实登录态、真实 Cookie、真实浏览器环境。
- 老柯已登录的账号本身就是最好的「防风控资产」。

纪律：
- 优先复用已存在的标签页；确需新建时用完立即关闭。
- 绝不关闭用户原本就开着的标签页。
- 导航后硬等待，不做高频轮询。
"""

from __future__ import annotations

import json
import random
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

import websocket  # websocket-client

# 复用老柯工作区里已验证的 CDP 连接参数
DEFAULT_TIMEOUT = 60


class CDPError(RuntimeError):
    """CDP 通信异常。"""


class Tab:
    """单个标签页的 CDP 会话。"""

    def __init__(self, ws_url: str, timeout: int = DEFAULT_TIMEOUT) -> None:
        self.ws = websocket.create_connection(ws_url, timeout=timeout)
        self._id = 0
        self._closed = False

    def send(self, method: str, **params: Any) -> Dict[str, Any]:
        """发送 CDP 命令并等待对应响应。"""
        if self._closed:
            raise CDPError("标签页已关闭")
        self._id += 1
        self.ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        while True:
            raw = self.ws.recv()
            if not raw:
                continue
            msg = json.loads(raw)
            if msg.get("id") == self._id:
                if "error" in msg:
                    raise CDPError(f"{method} 失败: {msg['error']}")
                return msg.get("result", {})

    def js(self, expression: str) -> Any:
        """在页面中执行 JS 并取回可序列化结果。

        脚本抛异常时返回 ``{"__error__": <描述>}``，而不是抛 CDPError ——
        抓取脚本里的一个拼写错误不该让整轮采集崩掉，同时错误信息要能
        穿透到日志里，否则只能看到「页面未就绪」这种无信息量的提示。
        """
        result = self.send(
            "Runtime.evaluate",
            expression=expression,
            returnByValue=True,
            awaitPromise=True,
        )
        res = result.get("result", {})
        if res.get("subtype") == "error":
            desc = res.get("description", "JS 执行错误")
            return {"__error__": desc}
        if res.get("type") == "object" and res.get("subclass") == "Error":
            return {"__error__": res.get("description", "JS 异常")}
        value = res.get("value")
        if isinstance(value, dict) and "__error__" in value:
            return value
        return value

    def close(self) -> None:
        """关闭 CDP 连接（不关闭页面本身）。"""
        if self._closed:
            return
        self._closed = True
        try:
            self.ws.close()
        except Exception:
            pass

    def __enter__(self) -> "Tab":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class ChromeClient:
    """Chrome 调试协议客户端。"""

    def __init__(self, host: str = "127.0.0.1", port: int = 9222) -> None:
        self.base = f"http://{host}:{port}"

    # ---------- HTTP 端点 ----------

    def _http(self, path: str, method: str = "GET", timeout: int = 20) -> Any:
        req = urllib.request.Request(self.base + path, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def available(self) -> bool:
        """检测 Chrome 调试端口是否在线。"""
        try:
            self._http("/json/version", timeout=5)
            return True
        except Exception:
            return False

    def version(self) -> Dict[str, Any]:
        return self._http("/json/version", timeout=5)

    def pages(self) -> List[Dict[str, Any]]:
        """列出所有标签页。"""
        try:
            data = self._http("/json/list", timeout=10)
        except Exception:
            return []
        return [p for p in data if p.get("type") == "page"]

    def find_tab(self, url_sub: str, host: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """按 URL 片段查找已存在的标签页。

        ``host`` 必须同时匹配域名：不同站点的帮助页 ID 可能相同，
        只按 ID 匹配会误复用他国标签页。
        """
        for page in self.pages():
            url = page.get("url", "")
            if url_sub not in url:
                continue
            if host and host not in url:
                continue
            return page
        return None

    def new_tab(self, url: str) -> Dict[str, Any]:
        """新建标签页。"""
        quoted = urllib.parse.quote(url, safe=":/?=&%")
        return self._http(f"/json/new?{quoted}", method="PUT", timeout=30)

    def close_tab(self, tab_id: str) -> None:
        """关闭标签页（只关自己开的）。"""
        try:
            self._http(f"/json/close/{tab_id}", method="PUT", timeout=10)
        except Exception:
            pass

    # ---------- 页面操作 ----------

    def open(self, url: str, hard_wait: int = 22, reuse: bool = True) -> "TabHandle":
        """打开 URL 并返回可操作的句柄。

        复用模式下仍会导航到目标 URL：榜单数据随时间变化，
        复用标签页却不刷新会拿到几分钟前的旧快照，破坏趋势分析的有效性。
        导航只发生在已有标签页上，不会新建窗口。
        """
        target = self.find_tab(url) if reuse else None
        created = False
        if target is None:
            target = self.new_tab(url)
            created = True
        tab = Tab(target["webSocketDebuggerUrl"])
        tab.send("Page.enable")
        tab.send("Runtime.enable")
        handle = TabHandle(self, tab, target, created)
        handle.navigate(url, hard_wait)
        return handle


class TabHandle:
    """标签页句柄：封装导航、轮询、清理。"""

    def __init__(
        self, client: ChromeClient, tab: Tab, target: Dict[str, Any], created: bool
    ) -> None:
        self.client = client
        self.tab = tab
        self.target = target
        self.created = created

    def navigate(self, url: str, hard_wait: int = 22) -> None:
        """导航到 URL 并硬等待（模拟人类浏览节奏的关键）。"""
        self.tab.js(f"location.href='{url}'")
        time.sleep(hard_wait + random.uniform(0, 4))

    def poll(self, expression: str, interval: int = 6, max_tries: int = 15) -> Any:
        """慢速轮询直到 JS 返回值满足条件。

        轮询间隔远大于人工刷新节奏，避免被识别为机器人。
        脚本异常时立即中止并回传错误详情，不做无谓重试。
        """
        result = None
        last_error = None
        for _ in range(max_tries):
            try:
                result = self.tab.js(expression)
            except CDPError as exc:
                last_error = str(exc)
                result = None
            if isinstance(result, dict) and result.get("__error__"):
                return {"ok": False, "reason": "js-error", "detail": result["__error__"]}
            if result:
                return result
            time.sleep(interval)
        if last_error:
            return {"ok": False, "reason": "cdp-error", "detail": last_error}
        return result

    def scroll_through(self, steps: int = 3, pause: float = 2.5) -> None:
        """滚动到底再回顶，触发懒加载内容（卖家精灵面板）渲染。

        面板数据不进 DOM 就抓不到销量/FBA 费用等关键字段，
        因此滚动不是可选项，而是抓取流程的必经步骤。
        """
        for _ in range(steps):
            try:
                self.tab.js("window.scrollTo(0, document.body.scrollHeight)")
            except CDPError:
                return
            time.sleep(pause)
        try:
            self.tab.js("window.scrollTo(0, 0)")
        except CDPError:
            pass
        time.sleep(1.5)

    def close(self) -> None:
        """释放资源：只关闭自己新建的标签页。"""
        self.tab.close()
        if self.created:
            self.client.close_tab(self.target.get("id", ""))

    def __enter__(self) -> "TabHandle":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
