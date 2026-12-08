#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""浏览商品 → 采集入库 → 数据库历史 的端到端验证。

验证用户提出的新架构（2026-12-08）：
    「浏览商品采集数据到数据库，同时从数据库获取历史数据」

流程：
1. 登录拿令牌；
2. 用「浏览商品」打开一个商品详情页（独立浏览器实例）；
3. 调 /browser/collect 把实时数据采集入库；
4. 查数据库，确认 products 表有实时字段（价格/库存/评分）；
5. 查 snapshots 表，确认有历史快照；
6. 查榜单接口，确认销量指标来自数据库历史（est_sales_30d / sales_source）。

用法::

    python scripts/verify_browser_collect.py
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

API = "http://127.0.0.1:3556/api/v1"

PASS, FAIL = 0, 0


def call(path, method="GET", payload=None, token=None, timeout=180):
    url = API + path
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"raw": raw}


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"✅ {name} — {detail}")
    else:
        FAIL += 1
        print(f"❌ {name} — {detail}")
    return ok


def main() -> int:
    print("=" * 66)
    print("浏览商品 → 采集入库 → 数据库历史 链路验证")
    print("=" * 66)

    # ---- 登录 ----
    status, body = call(
        "/auth/login", "POST", {"name": "admin", "password": "amzpilot"}
    )
    if status != 200:
        print(f"❌ 登录失败 status={status} body={body}")
        return 1
    token = body["data"]["token"]
    print("✅ 登录 — status=200")

    # ---- 拿一个已入库的 ASIN（用之前采集过的榜单商品）----
    from app.core.database import session_scope
    from app.models import Product
    from sqlalchemy import select

    with session_scope() as s:
        rows = list(s.execute(select(Product).limit(3)).scalars())
    if not rows:
        print("❌ 数据库里没有商品，请先跑一次采集")
        return 1
    asin = rows[0].asin
    product_url = rows[0].product_url or f"https://www.amazon.com/dp/{asin}"
    print(f"ℹ️  测试商品：{asin}  {product_url[:70]}")

    # ---- 1) 浏览商品（独立浏览器实例）----
    print("\n--- 1) 浏览商品（独立 browse 实例）---")
    status, body = call(
        "/browser/navigate", "POST", {"url": product_url, "wait": 3}, token
    )
    ok = status == 200 and body.get("success")
    check("浏览商品导航", ok, f"status={status} {body.get('message', '')}")
    if not ok:
        return 1

    final_url = body.get("data", {}).get("final_url", "")
    print(f"   最终 URL: {final_url[:90]}")
    check("页面是商品详情页", "/dp/" in final_url, final_url[:60])

    # ---- 2) 采集入库 ----
    print("\n--- 2) 采集入库 ---")
    status, body = call("/browser/collect", "POST", {"url": final_url, "wait": 0}, token)
    ok = status == 200 and body.get("success")
    check("采集入库", ok, f"status={status} {body.get('message', '')}")
    data = (body.get("data") or {})
    if ok:
        check("识别为商品详情", data.get("kind") == "product", f"kind={data.get('kind')}")
        check("入库条数 ≥ 1", int(data.get("saved") or 0) >= 1, f"saved={data.get('saved')}")
        d = data.get("data") or {}
        print(f"   抓到价格={d.get('price')} 评分={d.get('rating')} "
              f"评论={d.get('reviews')} 库存={d.get('stock')}")
        print(f"   可售状态={str(d.get('availability'))[:60]}")

    # ---- 3) 数据库核对 ----
    print("\n--- 3) 数据库核对 ---")
    with session_scope() as s:
        p = s.execute(select(Product).where(Product.asin == asin)).scalar_one_or_none()
    if p is None:
        check("商品主表存在", False, asin)
    else:
        check("商品主表存在", True, asin)
        check("实时字段已入库（价格）", p.price is not None, f"price={p.price}")
        check("实时字段已入库（可售状态）", bool(p.availability), f"availability={p.availability[:50]}")
        check("浏览时间已记录", p.browsed_at is not None, str(p.browsed_at))
        print(f"   stock={p.stock} rating={p.rating} reviews={p.reviews}")

    from app.models import Snapshot
    from sqlalchemy import select as sel

    with session_scope() as s:
        snaps = list(
            s.execute(
                sel(Snapshot).where(Snapshot.asin == asin).order_by(Snapshot.captured_at.desc())
            ).scalars()
        )
    check("快照已写入", len(snaps) >= 1, f"{len(snaps)} 条")
    if snaps:
        check("快照来源标记为 browser", snaps[0].source == "browser", snaps[0].source)

    # ---- 4) 榜单接口的销量来自数据库历史 ----
    print("\n--- 4) 榜单销量来自数据库历史 ---")
    status, body = call("/rankings?limit=20", token=token)
    ok = status == 200 and isinstance(body, list)
    check("榜单接口", ok, f"status={status}")
    if ok and body:
        with_hist = [
            i for i in body
            if i.get("sales_source") in ("plugin", "estimated")
            or i.get("appearances", 0) > 0
        ]
        check("榜单带历史派生指标", len(with_hist) > 0,
              f"{len(with_hist)}/{len(body)} 条带 appearances/sales_source")
        sample = with_hist[0] if with_hist else body[0]
        print(f"   样例 asin={sample.get('asin')} "
              f"sales_30d={sample.get('sales_30d')} "
              f"est_sales_30d={sample.get('est_sales_30d')} "
              f"sales_source={sample.get('sales_source')} "
              f"appearances={sample.get('appearances')}")

    # ---- 5) 趋势接口 ----
    status, body = call(f"/trend/{asin}", token=token)
    ok = status == 200 and body.get("success")
    check("趋势接口", ok, f"status={status}")
    if ok:
        d = body.get("data") or {}
        check(
            "趋势含历史点",
            len(d.get("points") or []) >= 1,
            f"{len(d.get('points') or [])} 个点, "
            f"est_sales_30d={d.get('est_sales_30d')}, source={d.get('sales_source')}",
        )

    print("\n" + "=" * 66)
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    print("=" * 66)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
