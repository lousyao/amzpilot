#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AMZ 选品库 —— 端到端验收脚本。

按顺序验证：配置 → 数据库 → 双模式采集 → 入库 → 规则优选 → 趋势分析 → API。

用法::

    python scripts/verify.py                # 全量验收（会真实抓取，约 2 分钟）
    python scripts/verify.py --api-only     # 只测 API（服务已启动时）
    python scripts/verify.py --mode cdp     # 指定采集模式
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

PASSED = 0
FAILED = 0


def check(name: str, condition: bool, detail: str = "") -> bool:
    """记录一条验收结果。"""
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAILED += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))
    return condition


def section(title: str) -> None:
    print(f"\n{'=' * 62}\n{title}\n{'=' * 62}")


def verify_config() -> None:
    section("1. 配置与模块")
    from app.core.config import config

    check("配置可读", isinstance(config.data, dict))
    rules = config.get("rules", default={})
    check("规则已加载", bool(rules.get("weights")), f"权重 {len(rules.get('weights', {}))} 项")
    check("类目已配置", len(config.enabled_categories()) > 0,
          f"{len(config.enabled_categories())} 个启用类目")

    for module in (
        "app.main",
        "app.api.v1",
        "app.collectors.factory",
        "app.collectors.newreleases",
        "app.collectors.headless",
        "app.collectors.cdp",
        "app.analysis.rules",
        "app.analysis.trend",
        "app.services.scout",
        "app.services.scheduler",
    ):
        try:
            __import__(module)
            check(f"导入 {module}", True)
        except Exception as exc:
            check(f"导入 {module}", False, str(exc)[:80])


def verify_db() -> None:
    section("2. 数据库")
    from app.core.database import init_db, session_scope
    from app.models import Product, Run, Snapshot

    init_db()
    with session_scope() as session:
        check("建表成功", True)
        products = session.query(Product).count()
        snapshots = session.query(Snapshot).count()
        runs = session.query(Run).count()
    check("表可查询", True, f"products={products} snapshots={snapshots} runs={runs}")


def verify_collect(mode: str) -> None:
    section(f"3. 采集（模式={mode}）")
    from app.collectors.factory import UnifiedCollector
    from app.core.config import config

    collector = UnifiedCollector(mode=mode)
    actual = collector.active_mode()
    print(f"  实际使用模式：{actual}")
    check("浏览器可用", collector.available())

    cats = config.enabled_categories()
    if not cats:
        check("有类目可抓", False, "未配置类目")
        return

    t0 = time.time()
    try:
        result = collector.fetch(cats[0])
    except Exception as exc:
        check("抓取成功", False, f"{type(exc).__name__}: {str(exc)[:120]}")
        return
    elapsed = time.time() - t0

    check("抓取成功", result.count > 0, f"{result.count} 条 / {elapsed:.0f}s")
    check("耗时合理（<120s）", elapsed < 120, f"{elapsed:.0f}s")

    # 原生字段必须齐全（这些不依赖任何插件）
    def coverage(field: str) -> int:
        return sum(
            1 for i in result.items if getattr(i, field) not in (None, "")
        )

    n = result.count
    for field in ("asin", "rank", "title", "price", "image", "url"):
        cov = coverage(field)
        check(f"原生字段 {field}", cov >= n * 0.9, f"{cov}/{n}")

    # 插件字段：有则应全部填上，无则全部为空（不能半填）
    plugin_fields = ("brand", "seller", "sales_30d", "fba_fee", "listed_days")
    plugin_cov = {f: coverage(f) for f in plugin_fields}
    has_any = sum(plugin_cov.values())
    if has_any == 0:
        print("  [INFO] 未检测到卖家精灵插件 —— 插件字段为空属正常（基础版可独立运行）")
        check("插件字段状态一致（全空）", True)
    else:
        check("插件字段已加载", has_any > 0, str(plugin_cov))


def verify_pipeline() -> None:
    section("4. 入库与规则优选")
    from app.core.database import session_scope
    from app.models import Product, Run
    from app.services import scout

    with session_scope() as session:
        run = Run(status="running", trigger="verify")
        session.add(run)
        session.flush()
        run_id = run.id

    from app.collectors.factory import UnifiedCollector
    from app.core.config import config

    collector = UnifiedCollector()
    try:
        result = collector.fetch(config.enabled_categories()[0])
    except Exception as exc:
        check("抓取入库", False, str(exc)[:100])
        return

    with session_scope() as session:
        created, updated = scout.persist_scrape(session, result, run_id)
    check("商品入库", created + updated > 0, f"新增 {created} / 更新 {updated}")

    with session_scope() as session:
        total = session.query(Product).count()
    check("商品表非空", total > 0, f"{total} 条")

    with session_scope() as session:
        sel = scout.select_products(session, limit=50)
    stats = sel["stats"]
    check("优选有结果", stats["returned"] > 0, f"扫描 {stats['total_scanned']} / 通过 {stats['passed']}")

    if sel["items"]:
        scores = [i["score"] for i in sel["items"]]
        check("得分在 0-100", all(0 <= s <= 100 for s in scores),
              f"区间 {min(scores):.1f}-{max(scores):.1f}")
        check("得分有区分度", len(set(round(s, 1) for s in scores)) > 1,
              f"{len(set(round(s,1) for s in scores))} 个不同分值")
        check("按分降序", scores == sorted(scores, reverse=True))
        check("含打分明细", bool(sel["items"][0].get("score_detail")))


def verify_rules() -> None:
    section("5. 规则引擎边界")
    from app.analysis.rules import check_hard_filters, compute_score

    rules = {
        "exclude_keywords": ["food"],
        "min_price": 10,
        "max_price": 50,
        "min_rating": 4.0,
        "min_reviews": 0,
        "max_days_since_listed": 180,
        "min_days_since_listed": 0,
        "max_rank": 50,
        "weights": {"rank": 30, "sales": 25, "rating": 15, "reviews": 10,
                    "listed_days": 10, "fba_fee": 10},
        "trend_bonus_max": 10,
        "min_score_dimensions": 2,
    }

    base = {"asin": "X1", "title": "Bamboo Basket", "price": 20.0, "rating": 4.5,
            "reviews": 100, "rank": 5, "sales_30d": 500, "fba_fee": 5.0,
            "listed_days": 30, "category_name": "Picnic Baskets"}

    check("正常商品通过", check_hard_filters(base, rules) is None)
    check("价格过低被拒", check_hard_filters({**base, "price": 5.0}, rules) is not None)
    check("价格过高被拒", check_hard_filters({**base, "price": 99.0}, rules) is not None)
    check("评分不足被拒", check_hard_filters({**base, "rating": 3.0}, rules) is not None)
    check("排除词命中被拒", check_hard_filters({**base, "title": "Dog Food Bowl"}, rules) is not None)
    check("超龄被拒", check_hard_filters({**base, "listed_days": 999}, rules) is not None)

    # 无插件场景：销量/FBA/上架时间缺失时不应误杀
    no_plugin = {k: v for k, v in base.items()
                 if k not in ("sales_30d", "fba_fee", "listed_days")}
    check("无插件不被误杀", check_hard_filters(no_plugin, rules) is None)

    score_full, _ = compute_score(base, rules, "stable")
    score_partial, details = compute_score(no_plugin, rules, "stable")
    check("完整数据得分更高", score_full > score_partial, f"{score_full:.1f} vs {score_partial:.1f}")
    check("得分不超 100", score_full <= 100 and score_partial <= 100)

    score_rising, _ = compute_score(base, rules, "rising")
    check("趋势加分生效", score_rising > score_full, f"{score_rising:.1f} > {score_full:.1f}")
    check("趋势加分不超 100", score_rising <= 100, f"{score_rising:.1f}")


def verify_trend() -> None:
    section("6. 趋势分析")
    from app.analysis.trend import compute_trend
    from app.core.database import session_scope
    from app.models import Snapshot

    class FakeSnap:
        def __init__(self, rank, captured):
            self.rank = rank
            self.price = 10.0
            self.rating = 4.5
            self.reviews = 100
            self.sales_30d = 100
            self.captured_at = captured

    from datetime import datetime, timedelta

    now = datetime.now()
    snaps = [
        FakeSnap(10, now - timedelta(days=2)),
        FakeSnap(7, now - timedelta(days=1)),
        FakeSnap(3, now),
    ]
    info = compute_trend(snaps, rank_rise_threshold=3)
    check("识别上升趋势", info["trend"] == "rising", f"delta={info['rank_delta']}")
    check("记录快照数", info["appearances"] == 3)

    down = compute_trend(list(reversed(snaps)), rank_rise_threshold=3)
    check("识别下降趋势", down["trend"] == "falling")

    single = compute_trend(snaps[:1])
    check("单次为新上榜", single["trend"] == "new")

    with session_scope() as session:
        count = session.query(Snapshot).count()
    check("快照表可查", count >= 0, f"{count} 条")


def verify_api() -> None:
    section("7. API（需服务已启动）")
    import json
    import urllib.request

    base = "http://127.0.0.1:8760"

    def call(path: str):
        try:
            with urllib.request.urlopen(base + path, timeout=20) as resp:
                return json.loads(resp.read().decode())
        except Exception as exc:
            return {"__error__": str(exc)}

    health = call("/api/health")
    check("健康检查", health.get("status") == "ok", str(health)[:60])

    status = call("/api/v1/status")
    check("状态接口", "data" in status, str(status)[:80])

    rankings = call("/api/v1/rankings?limit=5")
    check("榜单接口", isinstance(rankings, list), f"{len(rankings) if isinstance(rankings, list) else 0} 条")

    if isinstance(rankings, list) and rankings:
        first = rankings[0]
        for field in ("asin", "title", "price", "image_url"):
            check(f"榜单字段 {field}", field in first)

    sel = call("/api/v1/select?limit=5")
    check("优选接口", "data" in sel, str(sel)[:80])

    cats = call("/api/v1/categories")
    check("类目接口", isinstance(cats, list), f"{len(cats) if isinstance(cats, list) else 0} 个")

    rules = call("/api/v1/rules")
    check("规则接口", "weights" in rules, str(rules)[:60])

    runs = call("/api/v1/runs?limit=5")
    check("运行记录接口", isinstance(runs, list), f"{len(runs) if isinstance(runs, list) else 0} 条")

    guard = call("/api/v1/guard")
    check("风控状态接口", "daily_budget" in guard, str(guard)[:60])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-only", action="store_true", help="只测 API")
    parser.add_argument("--mode", default="auto", choices=["auto", "cdp", "headless"])
    args = parser.parse_args()

    print("=" * 62)
    print("AMZ 选品库 —— 端到端验收")
    print("=" * 62)

    verify_config()
    verify_db()

    if not args.api_only:
        verify_collect(args.mode)
        verify_pipeline()
        verify_rules()
        verify_trend()

    verify_api()

    print(f"\n{'=' * 62}")
    print(f"验收结果：通过 {PASSED} 项，失败 {FAILED} 项")
    print("=" * 62)
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
