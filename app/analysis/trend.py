"""走势分析：从历史快照计算排名趋势、上榜次数、销量增速。

数据来源：``snapshots`` 表按 asin 的时间序列。

趋势定义：
- ``rising``  最近一次排名比上一次上升 ≥ 阈值（默认 3 位）
- ``falling`` 最近一次排名比上一次下降 ≥ 阈值
- ``stable``  波动在阈值内
- ``new``     只出现过一次，无可比历史
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Snapshot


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


def compute_trend(
    snapshots: Sequence[Snapshot], rank_rise_threshold: int = 3
) -> Dict[str, Any]:
    """计算单个 ASIN 的趋势信息。

    Args:
        snapshots: 该 ASIN 的历史快照（时间升序）。
        rank_rise_threshold: 上升/下降判定阈值（名次）。

    Returns:
        含 ``trend`` / ``rank_delta`` / ``appearances`` / ``price_delta`` /
        ``sales_delta`` / ``points`` 的字典。
    """
    points: List[Dict[str, Any]] = [
        {
            "captured_at": s.captured_at.isoformat() if s.captured_at else None,
            "rank": s.rank,
            "price": s.price,
            "rating": s.rating,
            "reviews": s.reviews,
            "sales_30d": s.sales_30d,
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

    # 销量变化（近30天销量的快照差值，代表增长动能）
    sales = [s.sales_30d for s in snapshots if s.sales_30d is not None]
    if len(sales) >= 2:
        result["sales_delta"] = sales[-1] - sales[0]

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
