"""FBA 成本计算端点。"""

from __future__ import annotations

from typing import Any, Dict

from app.api.response import ResponseAPIRouter
from app.domain.fba_fee import calculate_fba_fee, estimate_profit
from app.domain.procurement import MatchRule, match_from_manual
from app.schemas import FbaEstimateRequest, ProcurementMatchRequest

router = ResponseAPIRouter()


@router.post("/fba/estimate")
def estimate(payload: FbaEstimateRequest) -> Dict[str, Any]:
    """计算美国站 FBA 配送费 + 利润预估。

    🔴 纯计算，不落库、不发网络请求 —— 前端可实时试算不同尺寸/采购价。
    """
    fee = calculate_fba_fee(
        length_in=payload.length_in,
        width_in=payload.width_in,
        height_in=payload.height_in,
        weight_lb=payload.weight_lb,
        price=payload.price,
        is_peak=payload.is_peak,
    )
    result = fee.to_dict()
    if payload.price is not None:
        result["profit"] = estimate_profit(
            price=payload.price,
            fee=fee,
            purchase_cost=payload.purchase_cost,
            freight=payload.freight,
        )
    return result

@router.post("/procurement/match")
def match_procurement(payload: ProcurementMatchRequest) -> Optional[Dict[str, Any]]:
    """采购价匹配：从候选中按规则选最优（1688 / 手动录入通用）。"""
    rule = MatchRule(
        key="custom",
        label="自定义规则",
        require_specs=tuple(payload.require_specs),
        max_price=payload.max_price,
        max_moq=payload.max_moq,
    )
    best = match_from_manual(payload.candidates, payload.target_specs, rule)
    return best.to_dict() if best else None
