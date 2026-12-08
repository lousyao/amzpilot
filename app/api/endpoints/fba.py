"""FBA 成本计算端点。"""

from __future__ import annotations

from typing import Any, Dict

from app.api.response import ResponseAPIRouter
from app.domain.fba_fee import calculate_fba_fee, estimate_profit
from app.schemas import FbaEstimateRequest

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
