"""采购价匹配规则（用户规划项 1+3）。

🔴 用户规划原文：
  1. 参考 MP 过滤规则 → 用于计算成本、采购价匹配最优
  3. 引入 1688 作为采购价来源（通过规则1匹配最终采购价）

设计（照抄 MP 的规则组思路）：
- ``ProcurementCandidate`` 是一个候选采购价（来自 1688 / 手动录入 / 其他渠道）。
- ``MatchRule`` 是一条过滤规则（型号匹配 / 价格区间 / 最小起订量 / 材质一致 / 评分）。
- ``match_best()`` 从候选里按规则过滤 + 打分，选出最优采购价。

本模块是纯领域规则：不访问 1688、不访问数据库。
外部数据源由调用方注入候选列表 —— 这样 1688 可以是爬虫、API 或手动录入，
规则引擎不关心来源，符合 MP 的 domain 分层。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True, slots=True)
class ProcurementCandidate:
    """一个采购价候选。"""

    source: str                      # 1688 / manual / other
    product_title: str
    price: float                     # 采购单价
    moq: int = 1                     # 最小起订量
    supplier: str = ""
    supplier_score: Optional[float] = None   # 供应商评分 0-5
    specs: Dict[str, str] = field(default_factory=dict)  # 材质/尺寸/颜色等
    url: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "product_title": self.product_title,
            "price": self.price,
            "moq": self.moq,
            "supplier": self.supplier,
            "supplier_score": self.supplier_score,
            "specs": dict(self.specs),
            "url": self.url,
        }


@dataclass(frozen=True, slots=True)
class MatchRule:
    """采购价匹配规则（可组合成规则组）。"""

    key: str
    label: str
    enabled: bool = True
    # 硬条件
    require_specs: Tuple[str, ...] = ()          # 必须一致的规格键（如 material/size）
    max_price: Optional[float] = None            # 采购价上限
    max_moq: Optional[int] = None                # 最大起订量
    min_supplier_score: Optional[float] = None   # 最低供应商评分
    # 打分权重
    weight_price: float = 0.5
    weight_score: float = 0.2
    weight_moq: float = 0.1
    weight_spec: float = 0.2


@dataclass(frozen=True, slots=True)
class MatchResult:
    """匹配结果。"""

    candidate: ProcurementCandidate
    score: float
    reasons: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            **self.candidate.to_dict(),
            "match_score": round(self.score, 2),
            "reasons": list(self.reasons),
        }


def _spec_similarity(target: Dict[str, str], candidate: Dict[str, str], keys: Tuple[str, ...]) -> float:
    """规格相似度：关键规格键命中率。"""
    if not keys:
        return 1.0
    hits = 0
    for k in keys:
        tv = (target.get(k) or "").strip().lower()
        cv = (candidate.get(k) or "").strip().lower()
        if tv and cv and tv == cv:
            hits += 1
    return hits / len(keys)


def _norm(value: float, lo: float, hi: float, invert: bool = False) -> float:
    """线性归一化到 0-1。"""
    if hi <= lo:
        return 0.0
    x = (value - lo) / (hi - lo)
    x = max(0.0, min(1.0, x))
    return 1.0 - x if invert else x


def match_best(
    candidates: Iterable[ProcurementCandidate],
    target_specs: Dict[str, str],
    rule: Optional[MatchRule] = None,
) -> Optional[MatchResult]:
    """从候选里按规则选最优采购价。

    Args:
        candidates: 候选列表（来自 1688 / 手动 / 其他渠道）
        target_specs: 目标商品的规格（材质/尺寸/颜色等）
        rule: 匹配规则；None 时用默认规则
    """
    rule = rule or MatchRule(key="default", label="默认规则")
    scored: List[MatchResult] = []
    candidates = list(candidates)
    if not candidates:
        return None

    prices = [c.price for c in candidates if c.price > 0]
    min_price, max_price = (min(prices), max(prices)) if prices else (0.0, 1.0)
    max_moq = max((c.moq for c in candidates), default=1)

    for cand in candidates:
        reasons: List[str] = []

        # 硬过滤
        if rule.max_price is not None and cand.price > rule.max_price:
            continue
        if rule.max_moq is not None and cand.moq > rule.max_moq:
            continue
        if rule.min_supplier_score is not None and (cand.supplier_score or 0) < rule.min_supplier_score:
            continue

        sim = _spec_similarity(target_specs, cand.specs, rule.require_specs)
        # 🔴 require_specs 是「必须一致」的硬条件，不是「尽量一致」。
        #    材质/尺寸对不上就是不同款，价格再低也不能参与最优匹配。
        if rule.require_specs and sim < 0.99:
            continue

        # 打分：价格越低越好、评分越高越好、起订量越小越好、规格越一致越好
        s_price = _norm(cand.price, min_price, max_price, invert=True)
        s_score = _norm(cand.supplier_score or 0, 0, 5)
        s_moq = _norm(float(cand.moq), 1.0, float(max_moq or 1), invert=True)
        s_spec = sim

        total = (
            rule.weight_price * s_price
            + rule.weight_score * s_score
            + rule.weight_moq * s_moq
            + rule.weight_spec * s_spec
        ) * 100

        if s_price > 0.8:
            reasons.append("价格优势")
        if sim >= 0.99 and rule.require_specs:
            reasons.append("规格完全一致")
        if (cand.supplier_score or 0) >= 4.5:
            reasons.append("高评分供应商")
        if s_moq > 0.8:
            reasons.append("起订量低")

        scored.append(MatchResult(cand, total, tuple(reasons)))

    if not scored:
        return None
    scored.sort(key=lambda r: r.score, reverse=True)
    return scored[0]


def match_from_manual(
    entries: List[Dict[str, Any]],
    target_specs: Dict[str, str],
    rule: Optional[MatchRule] = None,
) -> Optional[MatchResult]:
    """从手动录入的字典列表匹配（供 API 直接调用）。"""
    candidates = [
        ProcurementCandidate(
            source=str(e.get("source") or "manual"),
            product_title=str(e.get("product_title") or ""),
            price=float(e.get("price") or 0),
            moq=int(e.get("moq") or 1),
            supplier=str(e.get("supplier") or ""),
            supplier_score=(float(e["supplier_score"]) if e.get("supplier_score") is not None else None),
            specs=dict(e.get("specs") or {}),
            url=str(e.get("url") or ""),
        )
        for e in entries
    ]
    return match_best(candidates, target_specs, rule)
