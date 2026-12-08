"""规则引擎：筛选 + 打分 + 优选。

⚠️ 本模块是纯确定性规则，不调用任何 AI/LLM。
所有判断依据来自用户配置（config.json 的 rules 分区）与榜单事实字段。

两阶段设计（对应榜单机会发现方法的「候选 → 验证 → 排序」）：
1. **硬过滤**：命中排除词、价格越界、评分不足、评论不足、上架超龄、排名越界
   的直接剔除 —— 这些是不可协商的准入条件。
2. **加权打分**：对通过硬过滤的商品，按用户配置的权重给各维度打分，
   归一化后得到 0-100 的综合分，并叠加趋势加分。

权重是用户可配的：想让「销量」更重要就把 sales 权重调高，无需改代码。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.core.config import config


@dataclass
class ScoreDetail:
    """单维度的打分明细，用于前端解释「为什么排在这里」。"""

    dimension: str
    label: str
    raw_value: Optional[float]
    weight: float
    weighted: float
    normalized: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dimension": self.dimension,
            "label": self.label,
            "raw_value": self.raw_value,
            "weight": round(self.weight, 2),
            "weighted": round(self.weighted, 2),
            "normalized": round(self.normalized, 2),
        }


@dataclass
class EvaluatedProduct:
    """规则引擎对单个商品的评估结果。"""

    asin: str
    score: float
    trend: str
    details: List[ScoreDetail] = field(default_factory=list)
    rejected_reason: Optional[str] = None

    def detail_dict(self) -> Dict[str, Any]:
        return {
            "total": round(self.score, 2),
            "trend": self.trend,
            "dimensions": [d.to_dict() for d in self.details],
        }


# 排除词命中判定用的字段组合：标题 + 品牌 + 类目名
def _searchable_text(item: Dict[str, Any]) -> str:
    parts = [
        str(item.get("title") or ""),
        str(item.get("brand") or ""),
        str(item.get("category_name") or ""),
        str(item.get("seller") or ""),
    ]
    return " ".join(parts).lower()


def _norm(value: Optional[float], lo: float, hi: float, invert: bool = False) -> float:
    """把原始值线性归一化到 0-1。

    Args:
        value: 原始值，None 视为 0 分。
        lo: 区间下界（对应 0 分）。
        hi: 区间上界（对应 1 分）。
        invert: True 表示越小越好（如 FBA 费用）。

    Returns:
        0.0-1.0 的归一化得分。
    """
    if value is None:
        return 0.0
    if hi <= lo:
        return 1.0
    ratio = (float(value) - lo) / (hi - lo)
    ratio = max(0.0, min(1.0, ratio))
    return 1.0 - ratio if invert else ratio


def _days_since_listed(item: Dict[str, Any]) -> Optional[int]:
    """计算上架天数。

    优先用面板的 listed_days；缺失时用 street_date 绝对日期推算
    （listedDays 是相对抓取日计算的，隔天看会漂）。
    """
    listed = item.get("listed_days")
    if listed is not None:
        return int(listed)
    street = item.get("street_date")
    if not street:
        return None
    try:
        y, m, d = (int(x) for x in str(street)[:10].split("-"))
        return (date.today() - date(y, m, d)).days
    except (ValueError, TypeError):
        return None


def check_hard_filters(
    item: Dict[str, Any], rules: Dict[str, Any]
) -> Optional[str]:
    """执行硬过滤。

    Args:
        item: 商品字段字典。
        rules: 用户规则配置。

    Returns:
        命中排除项时返回原因描述；通过则返回 None。
    """
    text = _searchable_text(item)

    # 1. 排除词
    for kw in rules.get("exclude_keywords", []):
        kw_norm = str(kw).strip().lower()
        if kw_norm and kw_norm in text:
            return f"命中排除词「{kw}」"

    # 2. 价格区间
    #    价格是榜单原生字段，缺失说明页面结构变了，此时剔除是合理的
    price = item.get("price")
    min_price = rules.get("min_price")
    max_price = rules.get("max_price")
    if price is None:
        return "缺少价格信息"
    if min_price is not None and price < float(min_price):
        return f"价格 ${price:.2f} 低于下限 ${float(min_price):.2f}"
    if max_price is not None and price > float(max_price):
        return f"价格 ${price:.2f} 高于上限 ${float(max_price):.2f}"

    # 3. 评分（榜单原生字段，但少数商品可能无评分）
    min_rating = rules.get("min_rating")
    if min_rating:
        rating = item.get("rating")
        if rating is None:
            # 评分缺失 → 不直接剔除，避免误杀；但若规则要求必须评分则剔除
            if rules.get("require_rating"):
                return "缺少评分信息"
        elif rating < float(min_rating):
            return f"评分 {rating} 低于 {float(min_rating):.2f}"

    # 4. 评论数
    min_reviews = int(rules.get("min_reviews") or 0)
    if min_reviews:
        reviews = item.get("reviews")
        if reviews is None or reviews < min_reviews:
            return f"评论数不足 {min_reviews}"

    # 5. 上架时间窗口
    #    🔴 上架天数来自卖家精灵插件，没装插件时拿不到。
    #       此时【不能】因为缺这个字段就剔除商品，否则基础版一条都留不下。
    #       只有在规则明确要求上架时间窗口时才做限制，且缺失即视为不满足。
    days = _days_since_listed(item)
    max_days = rules.get("max_days_since_listed")
    min_days = rules.get("min_days_since_listed")
    if days is not None:
        if max_days and days > int(max_days):
            return f"上架 {days} 天，超过 {int(max_days)} 天上限"
        if min_days and days < int(min_days):
            return f"上架 {days} 天，少于 {int(min_days)} 天下限"
    elif (max_days or min_days) and rules.get("require_listed_days"):
        return "缺少上架时间信息"

    # 6. 榜单排名
    max_rank = rules.get("max_rank")
    if max_rank:
        rank = item.get("rank")
        if rank is not None and rank > int(max_rank):
            return f"排名 #{rank} 超出前 {int(max_rank)}"

    return None


def compute_score(
    item: Dict[str, Any],
    rules: Dict[str, Any],
    trend: str = "stable",
) -> Tuple[float, List[ScoreDetail]]:
    """对通过硬过滤的商品计算综合得分。

    六个维度加权归一化，再叠加趋势加分。

    🔴 缺失字段的处理原则：**按维度重新分配权重**，而不是简单给 0 分。
       没有卖家精灵插件时销量/FBA费用/上架天数全部为空，如果直接给 0 分，
       这些维度占的权重就等于被浪费 —— 所有商品会挤在同一个低分区间，
       排序失去区分度。正确做法是把这些维度的权重按比例分给有数据的维度。

    Args:
        item: 商品字段字典。
        rules: 用户规则配置（含 weights）。
        trend: 趋势标签（rising/stable/falling/new）。

    Returns:
        ``(总分, 打分明细列表)``。
    """
    weights: Dict[str, float] = rules.get("weights", {}) or {}
    details: List[ScoreDetail] = []

    def add(dim: str, label: str, raw: Optional[float], weight: float, norm: float) -> None:
        if weight <= 0:
            return
        details.append(
            ScoreDetail(
                dimension=dim,
                label=label,
                raw_value=raw,
                weight=float(weight),
                weighted=norm * float(weight),
                normalized=norm,
            )
        )

    # --- 排名：越靠前越好 ---
    rank = item.get("rank")
    max_rank = int(rules.get("max_rank") or 50)
    add("rank", "榜单排名", rank, float(weights.get("rank", 0)), _norm(rank, max_rank, 1))

    # --- 销量：越高越好（对数刻度，避免头部商品碾压）---
    sales = item.get("sales_30d")
    add(
        "sales",
        "近30天销量",
        sales,
        float(weights.get("sales", 0)),
        _norm(_log_scale(sales, 1000.0), 0.0, 1.0),
    )

    # --- 评分 ---
    rating = item.get("rating")
    add("rating", "商品评分", rating, float(weights.get("rating", 0)), _norm(rating, 0.0, 5.0))

    # --- 评论数：对数刻度 ---
    reviews = item.get("reviews")
    add(
        "reviews",
        "评论数",
        reviews,
        float(weights.get("reviews", 0)),
        _norm(_log_scale(reviews, 1000.0), 0.0, 1.0),
    )

    # --- 上架天数：越新越好 ---
    days = _days_since_listed(item)
    max_days = int(rules.get("max_days_since_listed") or 365)
    add(
        "listed_days",
        "上架天数",
        days,
        float(weights.get("listed_days", 0)),
        _norm(days, max_days, 0) if days is not None else 0.0,
    )

    # --- FBA 费用：越低越好 ---
    fee = item.get("fba_fee")
    add(
        "fba_fee",
        "FBA费用",
        fee,
        float(weights.get("fba_fee", 0)),
        _norm(fee, 0.0, 25.0, invert=True),
    )

    # 🔴 权重处理原则：缺失维度【不参与】打分，也【不】把权重摊给其他维度。
    #    否则会出现反直觉的结果：字段越全的商品得分反而更低（因为缺失维度
    #    的权重被摊给了少数几个高分维度，让它们"虚高"）。
    #    正确做法：有效维度按自身权重占比算出一个"局部分"，
    #    再按数据覆盖度打折 —— 数据越少，得分越保守。
    effective = [d for d in details if d.raw_value is not None]
    eff_weight = sum(d.weight for d in effective)
    total_weight = sum(d.weight for d in details)

    if effective and eff_weight > 0:
        # 局部分：只按有效维度自己的权重占比计算
        base = sum(d.normalized * d.weight for d in effective)
        local_score = base / eff_weight * 100.0
        # 覆盖度折扣：缺失维度越多，得分越保守
        coverage = eff_weight / total_weight if total_weight > 0 else 1.0
        # 覆盖度 100% → 系数 1.0；覆盖度 33%（3/9 维度）→ 系数约 0.83
        score = local_score * (0.75 + 0.25 * coverage)
        # 回写有效权重，前端展示「该维度实际权重占比」时用
        for d in effective:
            d.weight = d.weight / eff_weight * total_weight
            d.weighted = d.normalized * d.weight
    else:
        score = 0.0

    # 🔴 单一维度不能压过多维度商品：一个只靠「排名」撑起来的 100 分，
    #    并不比有价格/评分/评论多维验证的商品更优。
    #    用有效维度数做可信度折扣，维度越少折扣越重。
    min_dims = int(rules.get("min_score_dimensions") or 0)
    if min_dims and len(effective) < min_dims:
        score *= 0.6  # 维度不足，打折但不清零（用户可自行调高门槛剔除）

    # --- 趋势加分 ---
    # 🔴 趋势加分必须并入归一化基数，否则基础分 100 + 加分会突破 100 上限。
    #    严格封顶公式：加分后总分 = (基础分 + 加分) / (100 + 加分上限) × 100
    #    基础分满分且趋势为上升时，结果恰好是 100，不会溢出。
    bonus_max = float(rules.get("trend_bonus_max") or 0.0)
    if bonus_max > 0 and trend in ("rising", "new"):
        bonus = bonus_max if trend == "rising" else bonus_max * 0.5
        score = (score + bonus) / (100.0 + bonus_max) * 100.0
        details.append(
            ScoreDetail(
                "trend",
                "排名上升趋势" if trend == "rising" else "新上榜",
                None,
                bonus,
                bonus,
                1.0,
            )
        )
    score = max(0.0, min(100.0, score))

    return score, details


def _log_scale(value: Optional[float], scale: float) -> float:
    """对数缩放：把销量/评论数压到 0-1 区间，保留头部但不让其碾压。"""
    import math

    if value is None or value <= 0:
        return 0.0
    return min(1.0, math.log10(value + 1) / math.log10(scale + 1))


def evaluate(
    items: Sequence[Dict[str, Any]],
    rules: Optional[Dict[str, Any]] = None,
    trends: Optional[Dict[str, str]] = None,
) -> Tuple[List[EvaluatedProduct], List[Tuple[Dict[str, Any], str]]]:
    """批量评估商品。

    Args:
        items: 商品列表（字段字典）。
        rules: 规则配置，默认读全局配置。
        trends: asin -> 趋势标签。

    Returns:
        ``(通过评估的商品列表, 被剔除的商品及原因列表)``。
    """
    rules = rules if rules is not None else (config.get("rules", default={}) or {})
    trends = trends or {}

    passed: List[EvaluatedProduct] = []
    rejected: List[Tuple[Dict[str, Any], str]] = []

    for item in items:
        reason = check_hard_filters(item, rules)
        if reason:
            rejected.append((item, reason))
            continue
        trend = trends.get(item.get("asin", ""), "stable")
        score, details = compute_score(item, rules, trend)
        passed.append(
            EvaluatedProduct(
                asin=item.get("asin", ""),
                score=score,
                trend=trend,
                details=details,
            )
        )

    passed.sort(key=lambda e: e.score, reverse=True)
    return passed, rejected


def gross_margin(item: Dict[str, Any]) -> Optional[float]:
    """估算毛利率：``(售价 - FBA费用) / 售价``。

    未取到 FBA 费用或售价时返回 None，前端不展示该指标。
    注意：这不含采购成本与头程，只是「扣平台费后」的粗口径。
    """
    price = item.get("price")
    fee = item.get("fba_fee")
    if not price or fee is None:
        return None
    return max(0.0, (float(price) - float(fee)) / float(price) * 100.0)
