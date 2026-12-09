"""走势分析：从历史快照计算排名趋势、上榜次数、销量增速。

数据来源：``snapshots`` 表按 asin 的时间序列。
🔴 快照有两个来源（2026-12-08）：
   - ``ranking``：后台榜单定时采集
   - ``browser``：用户在「浏览商品」页浏览时顺手采集
   两者合成同一条序列 —— 浏览时看到的价格/库存变化也算进历史。

趋势定义：
- ``rising``  最近一次排名比上一次上升 ≥ 阈值（默认 3 位）
- ``falling`` 最近一次排名比上一次下降 ≥ 阈值
- ``stable``  波动在阈值内
- ``new``     只出现过一次，无可比历史

销量估算（``estimate_sales``）：
- 插件没装时没有真实销量字段 → 用【评论数增速】反推日均销量。
- 原理：亚马逊评论有滞后但与销量正相关，一个新评论约对应若干单。
- 🔴 这是【估算值】，不是平台真实销量，字段名带 ``est_`` 前缀区分。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Snapshot

# 评论数 → 销量的经验系数：一个评论对应的订单数区间中值。
# 亚马逊的评论率大致在 1%-3%（低频品类低、高频品类高），
# 这里取 2% 作为中性估计，误差在数量级内可接受。
REVIEW_TO_ORDER_RATIO = 0.02
# 单个评论对应的订单数（保守区间中值）
REVIEWS_PER_ORDER = 50


def load_history(
    session: Session, asins: Optional[Sequence[str]] = None, limit_per_asin: int = 30
) -> Dict[str, List[Snapshot]]:
    """载入快照历史。

    Args:
        session: 数据库会话。
        asins: 指定 ASIN 列表；None 表示全部。
        limit_per_asin: 每个 ASIN 保留的最近快照数。

    Returns:
        ``asin -> 按时间升序的快照列表``。
    """
    stmt = select(Snapshot).order_by(Snapshot.captured_at.asc())
    if asins:
        stmt = stmt.where(Snapshot.asin.in_(list(asins)))
    rows = list(session.execute(stmt).scalars())

    grouped: Dict[str, List[Snapshot]] = defaultdict(list)
    for row in rows:
        grouped[row.asin].append(row)

    # 只保留最近的 N 条，同时保持时间升序
    return {k: v[-limit_per_asin:] for k, v in grouped.items()}


def estimate_sales(
    snapshots: Sequence[Snapshot],
) -> Dict[str, Any]:
    """估算销量（插件字段缺失时的兜底）。

    优先用真实 ``sales_30d``；没有就用评论数增速反推：
    ``日均销量 ≈ 期间新增评论数 / 期间天数 × 单评论对应订单数``。

    Args:
        snapshots: 该 ASIN 的历史快照（时间升序）。

    Returns:
        ``{"est_sales_30d": int|None, "sales_source": str,
        "daily_growth": float|None, "review_delta": int}``。
    """
    result: Dict[str, Any] = {
        "est_sales_30d": None,
        "sales_source": "none",
        "daily_growth": None,
        "review_delta": 0,
    }
    if not snapshots:
        return result

    # 1) 有真实销量字段（装了卖家精灵插件）→ 直接用
    sales = [s.sales_30d for s in snapshots if s.sales_30d is not None]
    if sales:
        result["est_sales_30d"] = sales[-1]
        result["sales_source"] = "plugin"
        if len(sales) >= 2:
            result["daily_growth"] = round(
                (sales[-1] - sales[0]) / max(1, len(sales) - 1), 2
            )
        return result

    # 2) 无插件 → 用评论数增速反推
    reviewed = [(s.captured_at, s.reviews) for s in snapshots if s.reviews is not None]
    if len(reviewed) < 2:
        return result

    (t0, r0), (t1, r1) = reviewed[0], reviewed[-1]
    days = max((t1 - t0).total_seconds() / 86400.0, 1.0)
    review_delta = max(int(r1) - int(r0), 0)
    result["review_delta"] = review_delta

    if review_delta <= 0:
        return result

    daily_reviews = review_delta / days
    daily_orders = daily_reviews * REVIEWS_PER_ORDER
    result["est_sales_30d"] = int(round(daily_orders * 30))
    result["sales_source"] = "estimated"
    result["daily_growth"] = round(daily_reviews, 3)
    return result


def compute_trend(
    snapshots: Sequence[Snapshot], rank_rise_threshold: int = 3
) -> Dict[str, Any]:
    """计算单个 ASIN 的趋势信息。

    Args:
        snapshots: 该 ASIN 的历史快照（时间升序）。
        rank_rise_threshold: 上升/下降判定阈值（名次）。

    Returns:
        含 ``trend`` / ``rank_delta`` / ``appearances`` / ``price_delta`` /
        ``sales_delta`` / ``points`` / ``est_sales_30d`` 的字典。
    """
    points: List[Dict[str, Any]] = [
        {
            "captured_at": s.captured_at.isoformat() if s.captured_at else None,
            "rank": s.rank,
            # 商品页 BSR（大类/子类），由详情补全写入；老快照为 None
            "bsr_root": getattr(s, "bsr_root", None),
            "bsr_root_name": getattr(s, "bsr_root_name", ""),
            "bsr_sub": getattr(s, "bsr_sub", None),
            "bsr_sub_name": getattr(s, "bsr_sub_name", ""),
            "price": s.price,
            "rating": s.rating,
            "reviews": s.reviews,
            "sales_30d": s.sales_30d,
            # 🔴 getattr 兼容：测试用的 FakeSnap 可能没有这些新字段
            "stock": getattr(s, "stock", None),
            "source": getattr(s, "source", "ranking"),
        }
        for s in snapshots
    ]

    result: Dict[str, Any] = {
        "trend": "new",
        "rank_delta": 0,
        "appearances": len(snapshots),
        "price_delta": 0.0,
        "sales_delta": 0,
        "points": points,
    }

    if not snapshots:
        result.update(estimate_sales(snapshots))
        return result

    ranked = [s for s in snapshots if s.rank is not None]
    if len(ranked) >= 2:
        prev_rank, last_rank = ranked[-2].rank, ranked[-1].rank
        # 排名数字变小 = 名次上升
        delta = prev_rank - last_rank
        result["rank_delta"] = delta
        if delta >= rank_rise_threshold:
            result["trend"] = "rising"
        elif delta <= -rank_rise_threshold:
            result["trend"] = "falling"
        else:
            result["trend"] = "stable"
    elif len(snapshots) == 1:
        result["trend"] = "new"

    # 价格变化
    prices = [s.price for s in snapshots if s.price is not None]
    if len(prices) >= 2:
        result["price_delta"] = round(prices[-1] - prices[0], 2)

    # 每日数据统计口径：窗口、价格区间、排名最好——都由快照序列算，
    # 不依赖任何浏览器插件（插件缺失时也能给出可信的区间与变化）。
    if snapshots:
        first, last = snapshots[0].captured_at, snapshots[-1].captured_at
        if first and last:
            result["window_days"] = max(1, int((last - first).total_seconds() / 86400) + 1)
            result["first_at"] = first.isoformat()
            result["last_at"] = last.isoformat()
    if prices:
        # 与详情抽屉一致：用「中位数 3 倍带」剔除异常价（套餐价/加购价误抓）
        ordered = sorted(prices)
        median = ordered[len(ordered) // 2]
        clean = [p for p in prices if median / 3 <= p <= median * 3] or prices
        result["price_min"] = round(min(clean), 2)
        result["price_max"] = round(max(clean), 2)
        result["price_avg"] = round(sum(clean) / len(clean), 2)
        result["last_price"] = round(prices[-1], 2)
    ranks = [s.rank for s in snapshots if s.rank is not None]
    if ranks:
        result["rank_best"] = min(ranks)
        result["rank_worst"] = max(ranks)
        result["last_rank"] = ranks[-1]
    for key in ("bsr_root", "bsr_sub"):
        vals = [getattr(s, key) for s in snapshots if getattr(s, key) is not None]
        if vals:
            result[f"{key}_best"] = min(vals)
            result[f"{key}_last"] = vals[-1]
    result["observations"] = len(snapshots)

    # 销量变化（近30天销量的快照差值，代表增长动能）
    sales = [s.sales_30d for s in snapshots if s.sales_30d is not None]
    if len(sales) >= 2:
        result["sales_delta"] = sales[-1] - sales[0]

    # 库存变化（浏览采集才有）—— getattr 兼容 FakeSnap
    stocks = [
        getattr(s, "stock", None) for s in snapshots
        if getattr(s, "stock", None) is not None
    ]
    if len(stocks) >= 2:
        result["stock_delta"] = stocks[-1] - stocks[0]
    else:
        result["stock_delta"] = 0

    result.update(estimate_sales(snapshots))
    return result


def analyze(
    session: Session,
    asins: Optional[Sequence[str]] = None,
    rank_rise_threshold: int = 3,
    limit_per_asin: int = 30,
) -> Dict[str, Dict[str, Any]]:
    """批量计算趋势。

    Args:
        session: 数据库会话。
        asins: 指定 ASIN 列表；None 表示全部。
        rank_rise_threshold: 上升判定阈值。
        limit_per_asin: 每个 ASIN 的历史深度。

    Returns:
        ``asin -> 趋势信息字典``。
    """
    history = load_history(session, asins, limit_per_asin)
    return {
        asin: compute_trend(snaps, rank_rise_threshold)
        for asin, snaps in history.items()
    }


def trend_label(trend_info: Dict[str, Any]) -> str:
    """从趋势信息提取趋势标签。"""
    return str(trend_info.get("trend") or "new")
