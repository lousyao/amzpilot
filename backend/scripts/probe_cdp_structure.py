"""CDP 深层探测：定位「上架时间 / 商品属性表 / 销量 / 发货方」在新版详情页的 DOM 位置。

用法：
    .venv\\Scripts\\python.exe backend\\scripts\\probe_cdp_structure.py B0HBWJ6FS1
"""

from __future__ import annotations

import argparse
import json
import time

import requests
import websocket

CDP = "http://127.0.0.1:9222"

JS = r"""
(() => {
  const hits = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const t = (node.nodeValue || '').trim();
    if (/Date First Available|bought in past/i.test(t)) {
      let el = node.parentElement;
      const chain = [];
      for (let i = 0; i < 5 && el; i += 1) {
        chain.push(el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
          (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).slice(0, 3).join('.') : ''));
        el = el.parentElement;
      }
      hits.push({ text: t.slice(0, 80), chain });
      if (hits.length > 12) break;
    }
  }
  const containers = Array.from(document.querySelectorAll('[id*="productDetails" i], [id*="detailBullets" i], [id*="prodDet" i], [id*="productInformation" i], [id*="feature-bullets" i]'))
    .map((el) => ({ id: el.id, tag: el.tagName.toLowerCase(), rows: el.querySelectorAll('tr, li').length,
      text: (el.innerText || '').replace(/\s+/g, ' ').slice(0, 200) }))
    .slice(0, 12);
  const tables = Array.from(document.querySelectorAll('table')).slice(0, 8).map((tb) => ({
    cls: (tb.className || '').toString().slice(0, 60),
    rows: tb.querySelectorAll('tr').length,
    head: (tb.innerText || '').replace(/\s+/g, ' ').slice(0, 120),
  }));
  return { url: location.href, hits, containers, tables, innerLen: document.body.innerText.length };
})()
"""


def http(path: str, method: str = "GET", **kwargs):
    return requests.request(method, f"{CDP}{path}", timeout=20, **kwargs).json()


def evaluate(ws_url: str, expression: str):
    ws = websocket.create_connection(ws_url, timeout=40)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
            "expression": expression, "returnByValue": True, "awaitPromise": True}}))
        while True:
            message = json.loads(ws.recv())
            if message.get("id") == 1:
                result = message.get("result", {})
                if "exceptionDetails" in result:
                    raise RuntimeError(result["exceptionDetails"])
                return result["result"].get("value")
    finally:
        ws.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("asin")
    args = parser.parse_args()
    target = http(f"/json/new?https://www.amazon.com/dp/{args.asin}?th=1&psc=1", "PUT")
    try:
        for _ in range(30):
            time.sleep(2)
            if evaluate(target["webSocketDebuggerUrl"], "document.readyState") == "complete":
                break
        # 新版详情页有懒加载区块，滚动一次再读
        evaluate(target["webSocketDebuggerUrl"], "window.scrollTo(0, document.body.scrollHeight*0.6); 'ok'")
        time.sleep(3)
        print(json.dumps(evaluate(target["webSocketDebuggerUrl"], JS), ensure_ascii=False, indent=2))
    finally:
        try:
            http(f"/json/close/{target['id']}")
        except Exception:  # noqa: BLE001
            pass
