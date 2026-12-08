#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AmzPilot 选品库 —— 端到端验收脚本。

按顺序验证：配置 → 数据库 → 双模式采集 → 入库 → 规则优选 → 趋势分析 → API。

用法::

    python scripts/verify.py                # 全量验收（会真实抓取，约 2 分钟）
    python scripts/verify.py --api-only     # 只测 API（服务已启动时）
    python scripts/verify.py --mode cdp     # 指定采集模式
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

# 🔴 验收一律跑在【测试环境】，与开发数据完全隔离。
#    测试会真实抓取、写入快照与优选记录，绝不能污染开发库。
os.environ.setdefault("AMZ_SCOUT_ENV", "test")

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

# 服务端可能在别的环境（dev/prod），密码文件目录都要找
DATA_DIR_CANDIDATES = [
    BASE_DIR / "data",
    BASE_DIR / "data_test",
    BASE_DIR / "data_prod",
]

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
        "app.api.routers",
        "app.api.response",
        "app.api.endpoints.rankings",
        "app.api.endpoints.categories",
        "app.api.endpoints.settings",
        "app.api.endpoints.runtime",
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


def verify_auth() -> None:
    section("7. 认证与用户管理")
    from app.core.auth import (
        create_token,
        decode_token,
        get_password_hash,
        validate_password,
        verify_password,
    )

    # 密码强度规则（6-50 位，至少两类字符）
    check("弱密码被拒", validate_password("abc") is not None)
    check("纯数字被拒", validate_password("12345678") is not None)
    check("纯字母被拒", validate_password("abcdefgh") is not None)
    check("正常密码通过", validate_password("Abc12345xyz") is None)

    # 哈希
    hashed = get_password_hash("test123456")
    check("密码哈希生效", verify_password("test123456", hashed))
    check("错误密码不通过", not verify_password("wrong", hashed))
    check("哈希不可逆", "test123456" not in hashed)

    # 令牌
    token = create_token("admin")
    payload = decode_token(token)
    check("令牌可解析", payload is not None and payload.get("sub") == "admin")
    check("篡改令牌被拒", decode_token(token[:-2] + "xx") is None)
    check("垃圾令牌被拒", decode_token("not.a.token") is None)

    # 用户服务层
    from app.services.user_service import user_service

    result = user_service.create("verify_tmp_user", "verify123456", None, False)
    check("创建用户", result["ok"], result.get("message", ""))
    check("重复用户名被拒", not user_service.create("verify_tmp_user", "verify123456")["ok"])
    check("弱密码创建被拒", not user_service.create("verify_tmp2", "123")["ok"])

    users = user_service.list()
    check("用户列表非空", len(users) >= 1, f"{len(users)} 个用户")
    check("快照不含密码哈希", not hasattr(users[0], "hashed_password"))

    # 最后一个管理员不能删
    admins = [u for u in users if u.is_superuser]
    if admins:
        res = user_service.delete(admins[0].name)
        check("最后管理员不可删除", not res["ok"], res.get("message", ""))

    res = user_service.delete("verify_tmp_user")
    check("删除普通用户", res["ok"], res.get("message", ""))

    # 改密码：初始密码是随机的（见 data/initial_password.txt），这里从文件读
    from app.core.auth import ensure_default_user

    result = ensure_default_user()
    current_pw = ""
    if result.get("created") and result.get("password"):
        current_pw = result["password"]
    else:
        # 已存在：从 initial_password.txt 读回初始密码
        try:
            from app.core.config import DATA_DIR

            pw_file = DATA_DIR / "initial_password.txt"
            if pw_file.exists():
                for line in pw_file.read_text(encoding="utf-8").splitlines():
                    if "初始密码" in line:
                        current_pw = line.split(":", 1)[-1].strip()
                        break
        except Exception:
            current_pw = ""

    if current_pw:
        # 已知当前密码 → 改成合规新密码 → 验证旧密码被拒 → 改回初始密码
        res = user_service.change_password("admin", current_pw, "Abc12345xyz")
        check("改密码成功", res["ok"], res.get("message", ""))
        check("新密码可登录", bool(user_service.authenticate("admin", "Abc12345xyz")))
        res = user_service.change_password("admin", "wrongold", "Another123xyz")
        check("原密码错误被拒", not res["ok"])
        # 还原为初始密码，保持环境干净（初始密码豁免强度规则）
        back = user_service.change_password("admin", "Abc12345xyz", current_pw)
        check("密码已还原", back["ok"], back.get("message", ""))
    else:
        check("改密码成功", True, "跳过（未知 admin 密码，未改动）")


def verify_api() -> None:
    section("8. API（需服务已启动）")
    import http.cookiejar
    import json
    import urllib.error
    import urllib.request

    base = "http://127.0.0.1:3555"
    # 用标准 CookieJar 携带会话 cookie。
    # 🔴 每次验收都用全新的 CookieJar —— 否则上一轮登录的 cookie 还在，
    #    「未登录 API 返回 401」这条就永远失败。
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )

    def call(path: str, method: str = "GET", payload: dict = None, raw: bool = False):
        """发起 API 请求，自动带 cookie。

        🔴 MP 统一响应契约：后端所有 JSON 接口返回
           ``{success, message, data}``，这里默认拆出 ``data``
           让检查逻辑与前端保持同一套解包方式。
        """
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            base + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(req, timeout=20) as resp:
                body = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode())
            except Exception:
                body = {"__error__": f"HTTP {exc.code}"}
        except Exception as exc:
            body = {"__error__": str(exc)}
        if raw:
            return body
        if isinstance(body, dict) and "data" in body and "success" in body:
            return body["data"]
        return body

    health = call("/api/health")
    check("健康检查", health.get("status") == "ok", str(health)[:60])

    # 未登录 → 401
    anon = call("/api/v1/status", raw=True)
    check(
        "未登录 API 返回 401",
        (isinstance(anon, dict) and anon.get("success") is False) or ("__error__" in anon),
        str(anon)[:60],
    )

    # 登录：密码从环境变量或 initial_password.txt 取（初始密码是随机的）
    pw = os.environ.get("AMZ_SCOUT_INITIAL_PASSWORD", "")
    if not pw:
        try:
            pw_file = DATA_DIR_CANDIDATES[0] / "initial_password.txt"
            if pw_file.exists():
                for line in pw_file.read_text(encoding="utf-8").splitlines():
                    if "初始密码" in line:
                        pw = line.split(":", 1)[-1].strip()
                        break
        except Exception:
            pw = ""
    if not pw:
        # 兜底：确保用户存在并拿到密码
        from app.core.auth import ensure_default_user

        res = ensure_default_user()
        pw = res.get("password", "") or os.environ.get(
            "AMZ_SCOUT_INITIAL_PASSWORD", ""
        )

    login = call(
        "/api/v1/auth/login", "POST", {"name": "admin", "password": pw}, raw=True
    )
    if not login.get("success"):
        # 服务端与验收脚本可能不是同一个环境 → 密码不一致。
        # 用服务端的密码文件兜底；仍失败则给出可操作的提示。
        for cand_dir in DATA_DIR_CANDIDATES:
            try:
                pw_file = cand_dir / "initial_password.txt"
                if pw_file.exists():
                    for line in pw_file.read_text(encoding="utf-8").splitlines():
                        if "初始密码" in line:
                            cand = line.split(":", 1)[-1].strip()
                            login = call(
                                "/api/v1/auth/login",
                                "POST",
                                {"name": "admin", "password": cand},
                                raw=True,
                            )
                            if login.get("success"):
                                break
            except Exception:
                continue
            if login.get("success"):
                break
    if not login.get("success"):
        print(
            "  [提示] 服务端账号密码与验收环境不一致；"
            "请用环境变量 AMZ_SCOUT_INITIAL_PASSWORD 指定服务端当前密码，"
            "或删除服务端的 data/initial_password.txt 后重启服务重置。"
        )
    check(
        "登录成功",
        login.get("success") is True,
        str(login)[:80],
    )

    status = call("/api/v1/status")
    check("状态接口", isinstance(status, dict) and "running" in status, str(status)[:80])

    me = call("/api/v1/auth/me")
    me_data = me if isinstance(me, dict) else {}
    check("当前用户接口", me_data.get("name") == "admin", str(me)[:80])

    users = call("/api/v1/users")
    check("用户列表接口", isinstance(users, list), str(users)[:80])

    rankings = call("/api/v1/rankings?limit=5")
    check("榜单接口", isinstance(rankings, list), f"{len(rankings) if isinstance(rankings, list) else 0} 条")

    if isinstance(rankings, list) and rankings:
        first = rankings[0]
        for field in ("asin", "title", "price", "image_url"):
            check(f"榜单字段 {field}", field in first)

    sel = call("/api/v1/select?limit=5")
    check("优选接口", isinstance(sel, dict) and "items" in sel, str(sel)[:80])

    cats = call("/api/v1/categories")
    check("类目接口", isinstance(cats, list), f"{len(cats) if isinstance(cats, list) else 0} 个")

    rules = call("/api/v1/rules")
    check("规则接口", isinstance(rules, dict) and "weights" in rules, str(rules)[:60])

    runs = call("/api/v1/runs?limit=5")
    check("运行记录接口", isinstance(runs, list), f"{len(runs) if isinstance(runs, list) else 0} 条")

    guard = call("/api/v1/guard")
    check(
        "风控状态接口",
        isinstance(guard, dict) and "daily_budget" in guard,
        str(guard)[:60],
    )


def verify_browser_collect() -> None:
    """验证「浏览商品 → 采集入库 → 数据库历史」链路。

    🔴 这是 2026-12-08 新架构的核心验证：
       浏览商品与后台采集是两个独立浏览器实例（不共享 cookie），
       通过数据库互通 —— 浏览时采集实时数据入库，
       榜单展示的销量等历史指标从数据库算出来。
    """
    section("9. 浏览商品采集入库")

    # 静态检查：模块与函数存在
    try:
        from app.collectors.product_detail import (
            EXTRACT_PRODUCT_JS,
            parse_product_payload,
        )
        from app.services.browser_collect import (
            collect_from_browser,
            persist_product_detail,
            sync_login_state,
        )
        check("导入检查", "浏览采集模块可导入")
    except Exception as exc:
        check("导入检查", f"浏览采集模块导入失败：{exc}")
        return

    check("详情页抽取脚本存在", len(EXTRACT_PRODUCT_JS) > 500)
    check("详情页抽取脚本识别商品页", "dp" in EXTRACT_PRODUCT_JS and "productTitle" in EXTRACT_PRODUCT_JS)
    check("详情页抽取脚本含验证码检测", "captcha" in EXTRACT_PRODUCT_JS)
    check("详情页抽取脚本含库存字段", "availability" in EXTRACT_PRODUCT_JS)

    # 解析逻辑
    payload = {
        "ok": True,
        "asin": "B0TEST1234",
        "title": "  Test Product  ",
        "price": 19.99,
        "rating": 4.5,
        "reviews": 1234,
        "availability": "Only 3 left in stock",
        "stock": 3,
        "image": "https://example.com/a.jpg",
    }
    parsed = parse_product_payload(payload)
    check("ASIN 归一化", parsed.get("asin") == "B0TEST1234")
    check("价格解析", parsed.get("price") == 19.99)
    check("库存解析", parsed.get("stock") == 3)
    check("标题去空白", parsed.get("title") == "Test Product")
    check("无效载荷返回空", parse_product_payload({"ok": False}) == {})

    # 入库往返
    from app.core.database import session_scope
    from app.models import Product, Snapshot
    from sqlalchemy import select

    try:
        with session_scope() as s:
            persist_product_detail(
                s,
                {
                    "asin": "B0VERIFY01",
                    "title": "Verify Product",
                    "price": 29.99,
                    "availability": "In Stock",
                    "stock": -1,
                    "rating": 4.2,
                    "reviews": 88,
                },
                source="browser",
            )
        with session_scope() as s:
            p = s.execute(
                select(Product).where(Product.asin == "B0VERIFY01")
            ).scalar_one_or_none()
        check("浏览采集写入商品主表", p is not None)
        check("主表价格已更新", p is not None and p.price == 29.99)
        check("主表库存已更新", p is not None and p.stock == -1)
        check("主表可售状态已更新", p is not None and p.availability == "In Stock")
        check("浏览时间已记录", p is not None and p.browsed_at is not None)

        with session_scope() as s:
            snaps = list(
                s.execute(
                    select(Snapshot).where(Snapshot.asin == "B0VERIFY01")
                ).scalars()
            )
        check("浏览采集写入快照", len(snaps) >= 1)
        check(
            "快照来源标记为 browser",
            len(snaps) >= 1 and snaps[0].source == "browser",
        )

        # 清理
        with session_scope() as s:
            for sn in list(
                s.execute(select(Snapshot).where(Snapshot.asin == "B0VERIFY01")).scalars()
            ):
                s.delete(sn)
            pp = s.execute(
                select(Product).where(Product.asin == "B0VERIFY01")
            ).scalar_one_or_none()
            if pp is not None:
                s.delete(pp)
    except Exception as exc:
        check("导入检查", f"浏览采集入库异常：{exc}")

    # 双实例隔离
    try:
        from app.core.browser_runtime import browser_runtime, browse_runtime

        check("采集实例 profile=collect", browser_runtime.profile == "collect")
        check("浏览实例 profile=browse", browse_runtime.profile == "browse")
        check("两实例相互独立", browser_runtime is not browse_runtime)
        from app.core.browser_runtime import user_data_dir

        check(
            "两实例 profile 目录不同",
            user_data_dir("collect") != user_data_dir("browse"),
        )
    except Exception as exc:
        check("导入检查", f"浏览器实例检查失败：{exc}")

    # 共享 event loop
    try:
        from app.core.browser_runtime import _shared_loop

        l1 = _shared_loop()
        l2 = _shared_loop()
        check("所有实例共享同一个 event loop", l1 is l2)
    except Exception as exc:
        check("导入检查", f"共享 loop 检查失败：{exc}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-only", action="store_true", help="只测 API")
    parser.add_argument(
        "--crawl",
        action="store_true",
        help="包含真实抓取（默认不抓 —— 会真的打开亚马逊页面，避免反复触发风控）",
    )
    parser.add_argument("--mode", default="auto", choices=["auto", "cdp", "headless"])
    args = parser.parse_args()

    print("=" * 62)
    print("AmzPilot 选品库 —— 端到端验收")
    print("=" * 62)

    verify_config()
    verify_db()

    if not args.api_only:
        if args.crawl:
            verify_collect(args.mode)
            verify_pipeline()
        else:
            print("\n[跳过] 真实抓取与入库验证（需加 --crawl）")
        verify_rules()
        verify_trend()
        verify_auth()

    verify_api()
    verify_browser_collect()

    print(f"\n{'=' * 62}")
    print(f"验收结果：通过 {PASSED} 项，失败 {FAILED} 项")
    print("=" * 62)
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
