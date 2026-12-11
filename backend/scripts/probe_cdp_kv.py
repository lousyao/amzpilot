"""CDP 探测：导出详情页所有 key-value 属性对，确认可用的选品字段。

用法：
    .venv\\Scripts\\python.exe backend\\scripts\\probe_cdp_kv.py B0HBWJ6FS1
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
  const pairs = {};
  document.querySelectorAll('table.prodDetTable').forEach((tb) => {
    tb.querySelectorAll('tr').forEach((tr) => {
      const th = tr.querySelector('th, td.a-span3');
      const td = tr.querySelector('td.a-span9, td:last-child');
      if (th && td) {
        const k = th.textContent.replace(/\s+/g, ' ').trim();
        const v = td.textContent.replace(/\s+/g, ' ').trim();
        if (k) pairs[k] = v;
      }
    });
  });
  const text = document.body.innerText;
  const storeAplus = !!document.querySelector('#aplus, #aplus_feature_div');
  const sellerBadges = Array.from(document.querySelectorAll('#sellerProfileTriggerId, [offer-display-feature-name]'))
    .map((el) => (el.textContent || '').replace(/\s+/g, ' ').trim()).filter(Boolean).slice(0, 10);
  return {
    pairCount: Object.keys(pairs).length,
    pairs,
    hasDateFirstText: /Date First Available/i.test(text),
    boughtText: (text.match(/\d[\d,.]*K?\+?\s*bought in past (week|month)/i) || [null])[0],
    aplus: storeAplus,
    reviewCountText: (text.match(/([\d,]+)\s*ratings?/i) || [null])[0],
    offerFeatures: sellerBadges,
  };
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
        time.sleep(2)
        print(json.dumps(evaluate(target["webSocketDebuggerUrl"], JS), ensure_ascii=False, indent=2))
    finally:
        try:
            http(f"/json/close/{target['id']}")
        except Exception:  # noqa: BLE001
            pass
