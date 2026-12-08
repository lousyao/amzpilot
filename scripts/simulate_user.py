#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""模拟用户真实使用流程，逐环节检查前后端错误。

流程：登录 → 触发采集 → 看榜单 → 优选 → 添加自选 → 选品库 → 浏览商品 → 站点 → 实时日志
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
import http.cookiejar

BASE = "http://127.0.0.1:3555"
API = BASE + "/api/v1"

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

ERRORS: list[str] = []
WARNINGS: list[str] = []


def call(path, method="GET", payload=None, timeout=60, raw=False):
    """调用 API，返回 (status, body)。"""
    url = path if path.startswith("http") else API + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener.open(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", errors="replace")
            if raw:
                return r.status, body
            return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, {"raw": body[:300]}
    except Exception as e:
        return 0, {"error": str(e)}


def unwrap(r):
    """列表类接口返回裸数组，统一取出列表。"""
    if isinstance(r, list):
        return r
    if isinstance(r, dict):
        d = r.get("data")
        return d if isinstance(d, list) else []
    return []


def step(name, ok, detail=""):
    mark = "✅" if ok else "❌"
    print(f"{mark} {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        ERRORS.append(f"{name}: {detail}")
    return ok


print("=" * 66)
print("模拟用户流程测试")
print("=" * 66)

# ---------- 1. 登录 ----------
st, r = call("/auth/login", "POST", {"name": "admin", "password": "amzpilot"})
step("登录", st == 200 and r.get("success"), f"status={st} {r.get('message','')}")
if st != 200:
    print(json.dumps(r, ensure_ascii=False)[:400])
    sys.exit(1)

# ---------- 2. 状态 ----------
st, r = call("/status")
step("状态接口", st == 200 and "data" in r, f"status={st}")
if st == 200:
    d = r["data"]
    print(f"     guard={d.get('guard')}  challenge={d.get('challenge')}")

# ---------- 3. 类目 ----------
st, r = call("/categories")
cats = unwrap(r)
step("类目列表", st == 200 and len(cats) > 0, f"{len(cats)} 个类目")

# ---------- 4. 触发采集（真实抓取，最耗时） ----------
print("\n--- 触发采集（真实抓取，约 40 秒）---")
st, r = call("/run", "POST", {}, timeout=30)
step("触发采集", st == 200 and r.get("success"), f"status={st} {r.get('message','')}")

# 轮询等待采集完成（真实抓取耗时不定）
for _ in range(40):
    time.sleep(5)
    st_tmp, r_tmp = call("/runs?limit=1")
    tmp_runs = unwrap(r_tmp)
    if tmp_runs and tmp_runs[0].get("status") != "running":
        break
st, r = call("/runs?limit=3")
runs = unwrap(r)
if runs:
    run = runs[0]
    ok = run.get("status") == "success" and run.get("items_total", 0) > 0
    detail = (f"status={run.get('status')} 类目{run.get('categories_ok')}/"
              f"{run.get('categories_total')} 商品{run.get('items_total')} "
              f"msg={run.get('message','')[:40]}")
    if not ok and run.get("status") == "skipped":
        # skipped 可能是「类目间隔未到」的正常跳过，不是错误
        st_g, r_g = call("/status")
        gap = (r_g.get("data", {}).get("guard", {}) or {}).get("last_fetches", {})
        detail += f"（类目间隔保护生效，最近抓取：{list(gap.values())}）"
    step("采集完成", ok, detail)
else:
    step("采集完成", False, "无运行记录")

# ---------- 5. 榜单 ----------
st, r = call("/rankings?limit=10")
items = unwrap(r)
step("榜单列表", st == 200 and len(items) > 0, f"{len(items)} 条")
if items:
    it = items[0]
    missing = [k for k in ("asin", "title", "price", "image_url") if not it.get(k)]
    step("榜单字段完整", not missing, f"缺字段={missing}" if missing else "asin/标题/价格/主图齐全")
    if it.get("price"):
        step("价格有效", 0 < it["price"] < 10000, f"${it['price']}")

# ---------- 6. 优选 ----------
st, r = call("/select?limit=10")
data = r.get("data", {}) if isinstance(r, dict) else {}
sel_items = data.get("items", [])
step("规则优选", st == 200 and len(sel_items) > 0,
     f"扫描{data.get('stats',{}).get('total_scanned')} 通过{data.get('stats',{}).get('passed')} "
     f"返回{len(sel_items)}")
if sel_items:
    s0 = sel_items[0]
    step("优选含得分", s0.get("score") is not None, f"得分={s0.get('score')} 趋势={s0.get('trend')}")
    step("优选含明细", bool(s0.get("score_detail")), str(list((s0.get('score_detail') or {}).get('dimensions', [{}])[0].keys())[:4]))

# ---------- 7. 添加自选 ----------
if sel_items:
    target = sel_items[0]
    # 先清掉同 ASIN 的旧记录（保证脚本可重复运行）
    st0, r0 = call("/watchlist")
    for old_item in unwrap(r0):
        if old_item.get("asin") == target.get("asin"):
            call(f"/watchlist/{old_item['id']}", "DELETE")

    st, r = call("/watchlist", "POST", {
        "asin": target.get("asin"), "title": target.get("title"),
        "source": "ranking",
        "source_url": f"https://www.amazon.com/dp/{target.get('asin')}",
        "category_name": target.get("category_name", ""),
        "price": target.get("price"), "rating": target.get("rating"),
        "image_url": target.get("image_url", ""),
    })
    step("添加自选", st == 200 and r.get("success"), f"status={st} {r.get('message','')}")
    wid = (r.get("data") or {}).get("id")

    # 重复添加应被拒
    st2, r2 = call("/watchlist", "POST", {"asin": target.get("asin"), "title": "dup"})
    step("自选查重", st2 == 409, f"status={st2}")

    # 列表
    st3, r3 = call("/watchlist")
    wl = unwrap(r3)
    step("选品库列表", st3 == 200 and len(wl) >= 1, f"{len(wl)} 条 stats={r3.get('stats')}")

    # 状态流转
    if wid:
        st4, r4 = call(f"/watchlist/{wid}", "PUT", {"status": "tracking", "comment": "模拟备注"})
        step("自选改状态", st4 == 200 and (r4.get("data") or {}).get("status") == "tracking",
             f"status={st4} → {(r4.get('data') or {}).get('status_label')}")

# ---------- 8. 站点 ----------
st, r = call("/sites")
sites = unwrap(r)
step("站点列表", st == 200 and len(sites) > 0, f"{len(sites)} 个站点")
if sites:
    jp = next((s for s in sites if s["key"] == "jp"), None)
    if jp:
        st2, r2 = call("/sites/jp/url?path=/gp/new-releases")
        url = (r2.get("data") or {}).get("url", "")
        step("站点 URL 构造", st2 == 200 and "amazon.co.jp" in url, url)
    st3, r3 = call("/sites/resolve/url?url=https://www.amazon.com.au/x")
    step("站点反查", st3 == 200 and (r3.get("data") or {}).get("key") == "au",
         str((r3.get("data") or {}).get("name")))

# ---------- 9. 实时日志 ----------
st, r = call("/logging/recent?limit=10")
logs = unwrap(r)
step("日志历史", st == 200, f"{len(logs)} 条")
if logs:
    lv = {}
    for e in logs:
        lv[e.get("level")] = lv.get(e.get("level"), 0) + 1
    print(f"     级别分布: {lv}")

# SSE 连通性（带 token）
# SSE 是长连接：http.client/httpx 会缓冲到流结束才返回 → 必须用原始 socket 读
try:
    import socket

    lst, lbody = call("/auth/login", "POST", {"name": "admin", "password": "amzpilot"})
    stok = lbody["data"]["token"]
    host, port = "127.0.0.1", 3555
    sk = socket.create_connection((host, port), timeout=10)
    req = (
        f"GET /api/v1/logging?limit=3&token={stok} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Accept: text/event-stream\r\n\r\n"
    )
    sk.sendall(req.encode())
    buf = b""
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            chunk = sk.recv(4096)
            if not chunk:
                break
            buf += chunk
            if buf.count(b"data:") >= 2:
                break
        except socket.timeout:
            break
    sk.close()
    text = buf.decode("utf-8", errors="replace")
    got = text.count("data:")
    ctype = "text/event-stream" if "event-stream" in text else "?"
    step("SSE 日志流", got >= 1 and "200 OK" in text,
         f"收到 {got} 条事件, type={ctype}")
except Exception as exc:
    step("SSE 日志流", False, f"{type(exc).__name__}: {str(exc)[:60]}")

# ---------- 10. 静态资源 ----------
st, body = call(BASE + "/", raw=True, timeout=20)
step("反代首页", st == 200 and "<html" in body.lower(), f"status={st} len={len(body)}")

# ---------- 汇总 ----------
print("\n" + "=" * 66)
if ERRORS:
    print(f"发现 {len(ERRORS)} 个问题：")
    for e in ERRORS:
        print("  ❌", e)
else:
    print("✅ 全部环节通过")
print("=" * 66)
sys.exit(1 if ERRORS else 0)
