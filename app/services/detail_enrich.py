"""商品详情补全：把榜单商品补成「完整档案」。

🔴 为什么需要单独的补全任务（2026-12-09 用户要求）：
   榜单页（New Releases）只有排名 / 标题 / 价格 / 评分 / 评论数 ——
   品牌、BSR、上架日期、包装尺寸、规格这些【原生字段】只在商品详情页才有。
   之前只抓榜单，于是 brand 命中率 1/50、bsr/sales 全空。

   详情页字段分三类，必须分清：
   1. 原生字段（品牌 / BSR / Date First Available / 包装尺寸 / 卖点）——
      打开 /dp/<ASIN> 就能拿，不依赖任何插件；
   2. 每日统计（价格区间、排名最佳、评论增速、上榜次数）——
      由 snapshots 序列算，不靠抓页面（见 analysis/trend.py）；
   3. 第三方插件字段（近 30 天销量 / 销售额 / FBA 费用）——
      只有装了卖家精灵类插件且页面已渲染面板才能拿到，缺失时留空。

   本模块负责第 1 类：后台按「缺什么补什么」的队列打开详情页，
   成功与否都记 ``detail_at``，避免失败商品每轮占额度。

限速与调度：
- 每 5~9 秒一个商品；
- 后台采集任务在跑时自动让路（两个实例同时打亚马逊最容易被风控）；
- 共享每日请求预算（guard）。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, select

from app.core.antiban import BudgetExceeded, CaptchaDetected, guard
from app.core.config import config
from app.core.database import session_scope
from app.core.shutdown import is_stopping
from app.models import Product

logger = logging.getLogger("amzpilot")

def _detail_url(asin: str) -> str:
    """按当前站点拼商品详情 URL（多站点只改 system.site）。"""
    from app.services.sites import active_site

    return f"{active_site().base_url}/dp/{asin}"


DETAIL_WAIT = (4.0, 7.0)

_state: Dict[str, Any] = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "total": 0,
    "done": 0,
    "ok": 0,
    "fields": 0,
    "current": "",
    "current_asin": "",
    "errors": [],
    "last_error": None,
    "progress": [],
}

# 🔴 优先队列：用户点开的商品、当前浏览类目的商品排在最前面。
#    后台任务可能正跑着一大批（limit=300），这里插入后下一个就轮到，
#    不用停任务、不用改 limit。
_queue: List[str] = []
_queue_lock = threading.Lock()


def status() -> Dict[str, Any]:
    """补全任务状态 + 待补全数量（供前端展示进度）。"""
    out = dict(_state)
    out["errors"] = list(_state["errors"])[-20:]
    out["progress"] = list(_state["progress"])[-20:]
    with session_scope() as db:
        out["pending"] = db.execute(
            select(func.count()).select_from(Product).where(*_need_clause())
        ).scalar_one()
        out["products"] = db.execute(select(func.count()).select_from(Product)).scalar_one()
        out["with_brand"] = db.execute(
            select(func.count()).select_from(Product).where(Product.brand != "")
        ).scalar_one()
        out["with_bsr"] = db.execute(
            select(func.count()).select_from(Product).where(Product.bsr.is_not(None))
        ).scalar_one()
        out["with_package"] = db.execute(
            select(func.count())
            .select_from(Product)
            .where(Product.package_length_in.is_not(None))
        ).scalar_one()
    return out


def _need_clause():
    """「缺原生字段」判定：detail_at 为空，且品牌 / BSR / 包装尺寸任一缺失。"""
    return (
        Product.detail_at.is_(None),
        or_(
            Product.brand == "",
            Product.bsr.is_(None),
            Product.package_length_in.is_(None),
        ),
    )


def _candidates(limit: int) -> List[str]:
    with session_scope() as db:
        rows = db.execute(
            select(Product.asin)
            .where(*_need_clause())
            .order_by(Product.last_seen.desc(), Product.asin.asc())
            .limit(limit)
        ).scalars().all()
    return list(rows)


def enrich_async(limit: int = 60, asins: Optional[List[str]] = None) -> bool:
    """后台启动详情补全。已在运行返回 False（用 enqueue 往运行中的任务插队）。"""
    if _state["running"]:
        return False
    targets = [a.strip().upper() for a in (asins or []) if a and a.strip()]
    if not targets:
        targets = _candidates(limit)
    with _queue_lock:
        _queue.clear()
        _queue.extend(dict.fromkeys(targets))
    _state.update(
        running=True,
        started_at=datetime.now().isoformat(),
        finished_at=None,
        total=len(targets),
        done=0,
        ok=0,
        fields=0,
        current="",
        current_asin="",
        errors=[],
        last_error=None,
        progress=[],
    )
    threading.Thread(
        target=_worker,
        args=(max(1, limit),),
        daemon=True,
        name="detail-enrich",
    ).start()
    return True


def enqueue(asins: List[str], front: bool = True) -> int:
    """把 ASIN 插到补全队列最前面；任务没在跑就顺手启动。

    返回本次真正新增（去重后）的数量。
    """
    clean = list(dict.fromkeys(a.strip().upper() for a in asins if a and a.strip()))
    if not clean:
        return 0
    if _state["running"]:
        with _queue_lock:
            before = len(_queue)
            if front:
                _queue[:0] = [a for a in clean if a not in _queue]
            else:
                _queue.extend([a for a in clean if a not in _queue])
            added = len(_queue) - before
        _state["total"] += added
        if added:
            _ex_progress(f"插入优先队列 {added} 个商品")
        return added
    enrich_async(len(clean), clean)
    return len(clean)


def _take_next(need: int) -> Optional[str]:
    with _queue_lock:
        if _queue:
            return _queue.pop(0)
    # 队列空了再从库里捞，避免一次性把几千个 ASIN 塞进内存
    candidates = _candidates(max(5, need))
    with _queue_lock:
        _queue.extend(candidates)
        if _queue:
            return _queue.pop(0)
    return None


def _worker(limit: int) -> None:
    import asyncio
    import random

    from app.collectors.product_detail import EXTRACT_PRODUCT_JS, parse_product_payload
    from app.core.browser_runtime import get_runtime
    from app.services.browser_collect import persist_product_detail

    runtime = get_runtime("collect")

    try:
        if not _state["total"]:
            _ex_progress("没有需要补全的商品")
            return
        if not runtime.ensure_browser():
            raise RuntimeError("浏览器不可用")

        page = runtime.submit(runtime._new_page, timeout=60)

        async def fetch(asin: str) -> Dict[str, Any]:
            guard.check_budget()
            guard.consume(1)
            if guard.in_cooldown():
                raise RuntimeError("COOLDOWN")
            await page.goto(_detail_url(asin), wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(random.uniform(*DETAIL_WAIT))
            payload = await page.evaluate(EXTRACT_PRODUCT_JS)
            return payload or {}

        from app.services import scheduler as _scheduler_mod

        scheduler_obj = getattr(_scheduler_mod, "scheduler", None)

        while _state["done"] < _state["total"] and not is_stopping():
            asin = _take_next(max(5, _state["total"] - _state["done"]))
            if not asin:
                break
            while scheduler_obj is not None and scheduler_obj.is_running and not is_stopping():
                _state["current"] = "等待采集任务结束"
                _sleep(12)

            _state["current"] = asin
            _state["current_asin"] = asin
            try:
                from app.core.page_lock import page_lock

                with page_lock:
                    payload = runtime.submit(lambda: fetch(asin), timeout=180)
                if payload.get("reason") == "captcha":
                    guard.trigger_cooldown("详情补全命中验证码")
                    raise CaptchaDetected("详情补全命中验证码，已熔断冷却")
                data = parse_product_payload(payload)
                if not data:
                    raise RuntimeError(payload.get("reason") or "未解析出商品信息")
                with session_scope() as db:
                    persist_product_detail(db, data, source="detail")
                    row = db.execute(
                        select(Product).where(Product.asin == asin)
                    ).scalar_one_or_none()
                    if row is not None:
                        row.detail_at = datetime.now()
                _state["ok"] += 1
                filled = sum(
                    1
                    for k in ("brand", "bsr", "package_length_in", "date_first_available")
                    if data.get(k) not in (None, "")
                )
                _state["fields"] += filled
                _state["done"] += 1
                _ex_progress(f"{asin} 补全成功（{filled} 个原生字段）")
            except (BudgetExceeded, CaptchaDetected) as exc:
                _state["last_error"] = str(exc)
                _ex_progress(f"任务暂停：{exc}")
                break
            except RuntimeError as exc:
                if "COOLDOWN" in str(exc) or "CAPTCHA" in str(exc):
                    _state["last_error"] = str(exc)
                    _ex_progress("触发风控冷却，任务暂停")
                    break
                _mark_failed(asin, exc)
            except Exception as exc:  # noqa: BLE001
                _mark_failed(asin, exc)
            _sleep(random.uniform(3, 6))

        try:
            page.close()
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        logger.exception("[detail] 补全任务失败")
        _state["last_error"] = str(exc)
        _ex_progress(f"失败：{exc}")
    finally:
        _state["running"] = False
        _state["current"] = ""
        _state["finished_at"] = datetime.now().isoformat()
        _ex_progress(
            "结束：成功 %d/%d，补到原生字段 %d 个"
            % (_state["ok"], _state["total"], _state["fields"])
        )


def enrich_one(asin: str) -> Dict[str, Any]:
    """同步补全单个 ASIN（详情抽屉「刷新详情」用，约 10 秒）。"""
    import asyncio
    import random

    from app.collectors.product_detail import EXTRACT_PRODUCT_JS, parse_product_payload
    from app.core.browser_runtime import get_runtime
    from app.services.browser_collect import persist_product_detail

    asin = asin.strip().upper()
    runtime = get_runtime("collect")
    if not runtime.ensure_browser():
        raise RuntimeError("浏览器不可用")

    page = runtime.submit(runtime._new_page, timeout=60)

    async def run() -> Dict[str, Any]:
        try:
            guard.check_budget()
            guard.consume(1)
            await page.goto(_detail_url(asin), wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(random.uniform(*DETAIL_WAIT))
            return await page.evaluate(EXTRACT_PRODUCT_JS) or {}
        finally:
            try:
                await page.close()
            except Exception:  # noqa: BLE001
                pass

    from app.core.page_lock import page_lock

    # 与后台任务串行：单次刷新也不能和类目展开/补全同时打页面
    with page_lock:
        payload = runtime.submit(run, timeout=180)
    if payload.get("reason") == "captcha":
        guard.trigger_cooldown("详情补全命中验证码")
        raise CaptchaDetected("亚马逊要求人机验证，请稍后再试")
    data = parse_product_payload(payload)
    if not data:
        raise RuntimeError(payload.get("reason") or "未解析出商品信息")
    with session_scope() as db:
        persist_product_detail(db, data, source="detail")
        row = db.execute(select(Product).where(Product.asin == asin)).scalar_one_or_none()
        if row is not None:
            row.detail_at = datetime.now()
    return data


def _mark_failed(asin: str, exc: Exception) -> None:
    """失败也记 detail_at：避免「打不开的页面」每轮都占一个额度。"""
    _state["done"] += 1
    _state["errors"].append(f"{asin}: {exc}")
    _state["errors"] = _state["errors"][-20:]
    logger.warning("[detail] %s 补全失败：%s", asin, exc)
    _ex_progress(f"{asin} 补全失败：{exc}")
    try:
        with session_scope() as db:
            row = db.execute(select(Product).where(Product.asin == asin)).scalar_one_or_none()
            if row is not None:
                row.detail_at = datetime.now()
    except Exception:  # noqa: BLE001
        pass


def _ex_progress(message: str) -> None:
    _state["progress"] = (_state["progress"] or [])[-19:] + [message]
    logger.info("[detail] %s", message)


def _sleep(seconds: float) -> None:
    import time

    for _ in range(int(max(1, seconds))):
        if is_stopping():
            return
        time.sleep(1)
