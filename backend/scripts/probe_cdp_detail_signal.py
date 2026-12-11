"""通过 CDP 抽样读取 Amazon 详情页上的选品信号。

用途：验证「上架时间 / 近月销量 / 发货方 / 属性表」在真实浏览器会话中是否可得，
为「设定 → 资源规则」商品化改造提供字段证据。
浏览器需以 --remote-debugging-port=9222 启动；脚本只新开临时标签页并在读完后关闭。

用法：
    .venv\\Scripts\\python.exe backend\\scripts\\probe_cdp_detail_signal.py B0HBWJ6FS1 B0HG8YBJ4W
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
  const txt = (sel) => {
    const el = document.querySelector(sel);
    return el ? el.textContent.replace(/\s+/g, ' ').trim() : null;
  };
  const rowByLabel = (label) => {
    const nodes = Array.from(document.querySelectorAll('tr, li, div'));
    for (const n of nodes) {
      const t = (n.textContent || '').replace(/\s+/g, ' ');
      if (t.includes(label) && t.length < 220) return t.trim();
    }
    return null;
  };
  const attrs = {};
  document.querySelectorAll('#productDetails_detailBullets_sections1 tr').forEach((tr) => {
    const th = tr.querySelector('th, td.a-span3');
    const td = tr.querySelector('td.a-span9, td:last-child');
    if (th && td) attrs[th.textContent.trim()] = td.textContent.replace(/\s+/g, ' ').trim();
  });
  document.querySelectorAll('#detailBullets_feature_div li').forEach((li) => {
    const spans = li.querySelectorAll('span');
    if (spans.length >= 3) {
      const key = (spans[0].textContent || '').replace(/[:：\s\u200f\u200e]/g, '');
      const val = (spans[spans.length - 1].textContent || '').replace(/\s+/g, ' ').trim();
      if (key) attrs[key] = val;
    }
  });
  const boughtText = (document.body.innerText.match(/\d[\d,.]*K?\+?\s*bought in past month/) || [null])[0];
  return {
    url: location.href,
    title: document.title.slice(0, 90),
    captcha: /Type the characters you see|Enter the characters you see/i.test(document.body.innerText),
    bought: txt('#pqv-bought-in-last-month') || txt('#social-proofing-faceout-title-tk_bought') || boughtText,
    dateFirst: rowByLabel('Date First Available'),
    shipsFrom: rowByLabel('Ships from'),
    soldBy: rowByLabel('Sold by'),
    availability: txt('#availability'),
    attrKeys: Object.keys(attrs),
    attrsSample: Object.fromEntries(Object.entries(attrs).slice(0, 14)),
    bsr: rowByLabel('Best Sellers Rank'),
  };
})()
"""


def http(path: str, method: str = "GET", **kwargs):
    return requests.request(method, f"{CDP}{path}", timeout=20, **kwargs).json()


def evaluate(ws_url: str, expression: str) -> dict:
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


def probe(asin: str) -> dict:
    target = http(f"/json/new?https://www.amazon.com/dp/{asin}?th=1&psc=1", "PUT")
    target_id, ws_url = target["id"], target["webSocketDebuggerUrl"]
    try:
        for _ in range(40):
            time.sleep(2)
            state = evaluate(ws_url, "document.readyState")
            if state == "complete":
                break
        time.sleep(3)
        return evaluate(ws_url, JS)
    finally:
        try:
            http(f"/json/close/{target_id}")
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("asins", nargs="+")
    parser.add_argument("--interval", type=float, default=10.0)
    args = parser.parse_args()
    for index, asin in enumerate(args.asins):
        if index:
            time.sleep(args.interval)
        try:
            data = probe(asin)
        except Exception as error:  # noqa: BLE001
            print(f"== {asin} failed: {error}")
            continue
        print(f"== {asin}")
        print(json.dumps(data, ensure_ascii=False, indent=2))
