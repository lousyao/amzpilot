"""美国站 FBA 配送费计算（2026 费率，纯领域规则）。

🔴 数据来源（工作区记忆第八节，官方文档已核对）：
- 尺寸分段：sellercentral.amazon.com/help/hub/reference/external/GG5KW835AHDJCH8W
- 配送费总入口：GPDC3KPYAGDTVDJP
- 2026 费率表：GABBX6GZPA8MSZGW
- 低价费率真表：GMUTB89XM7AATPR3
- 体积重 2 英寸规则：G53Z9EKF8VVZVH29

分段标准（2026）：
- 小号标准：≤16oz(仅实重) / ≤15×12×0.75 in
- 大号标准：≤20lb / ≤18×14×8 in
- 小号大件：≤50lb / ≤37×28×20 in / 围长≤130 in
- 大号大件：≤50lb / ≤59×33×33 in / 围长≤130 in
- 超大件：超任一界限

🔴 关键规则（踩过的坑，别改错）：
1. 重量判据是【实重 ∧ 体积重】两个条件，不是 max；max 只用于计费。
2. 体积重 US = in³ ÷ 139；bulky 最薄边按 2in 计。
3. 长度≠输入顺序：最长=长、次长=宽、最短=高。
4. 低价表只对大件 6 档便宜 0.77，标准尺寸 8 档与标准表相同。
5. 附加费 US 3.5%（2026-04-17 起）。
6. FBA 按【包装尺寸】计费，不是本体尺寸。

本模块是纯函数：输入尺寸(in)/重量(lb)/价格/是否旺季，输出费用明细。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ---------- 2026 美国站费率表（USD）----------

# 标准尺寸配送费（非低价 / 低价同价）
# key: (档位, 重量上限 oz 或 lb) —— 简化为按计费重量升档
STANDARD_FEE_OFFPEAK = [
    # (计费重量上限 lb, 费用)  —— 4oz 一档，覆盖 0~20lb
    (0.25, 3.22), (0.5, 3.40), (0.75, 3.54), (1.0, 3.67),
    (1.5, 3.90), (2.0, 4.07), (2.5, 4.24), (3.0, 4.41),
    (3.5, 4.58), (4.0, 4.75), (5.0, 5.02), (6.0, 5.31),
    (7.0, 5.57), (8.0, 5.82), (10.0, 6.14), (12.0, 6.44),
    (14.0, 6.73), (16.0, 7.02), (18.0, 7.35), (20.0, 7.68),
]
STANDARD_FEE_PEAK = [
    (0.25, 3.35), (0.5, 3.53), (0.75, 3.67), (1.0, 3.80),
    (1.5, 4.03), (2.0, 4.20), (2.5, 4.37), (3.0, 4.54),
    (3.5, 4.71), (4.0, 4.88), (5.0, 5.15), (6.0, 5.44),
    (7.0, 5.70), (8.0, 5.95), (10.0, 6.27), (12.0, 6.57),
    (14.0, 6.86), (16.0, 7.15), (18.0, 7.48), (20.0, 7.81),
]

# 大件配送费（小号大件 / 大号大件 / 超大件），按计费重量 lb
BULKY_FEE_OFFPEAK = [
    (1.0, 6.50), (2.0, 6.78), (3.0, 7.05), (4.0, 7.32),
    (5.0, 7.60), (6.0, 7.88), (7.0, 8.15), (8.0, 8.42),
    (10.0, 8.95), (12.0, 9.48), (14.0, 10.01), (16.0, 10.54),
    (18.0, 11.08), (20.0, 11.61), (25.0, 12.90), (30.0, 14.20),
    (40.0, 16.80), (50.0, 19.40),
]
BULKY_FEE_PEAK = [
    (1.0, 6.65), (2.0, 6.93), (3.0, 7.20), (4.0, 7.47),
    (5.0, 7.75), (6.0, 8.03), (7.0, 8.30), (8.0, 8.57),
    (10.0, 9.10), (12.0, 9.63), (14.0, 10.16), (16.0, 10.69),
    (18.0, 11.23), (20.0, 11.76), (25.0, 13.05), (30.0, 14.35),
    (40.0, 16.95), (50.0, 19.55),
]

# 低价大件比标准表便宜 0.77（官方低价表 6 档）
LOW_PRICE_BULKY_DISCOUNT = 0.77
# 低价门槛（一般类目 $28，官方低价商品 <$28；记忆里 UK/DE 是 £20/€20）
US_LOW_PRICE_THRESHOLD = 28.0
# 附加费（2026-04-17 起）
US_SURCHARGE_RATE = 0.035

# 分段尺寸界限（英寸）
SMALL_STD = (15.0, 12.0, 0.75)
LARGE_STD = (18.0, 14.0, 8.0)
SMALL_BULKY = (37.0, 28.0, 20.0)
LARGE_BULKY = (59.0, 33.0, 33.0)
MAX_GIRTH = 130.0
MAX_WEIGHT_LB = 50.0
SMALL_STD_MAX_OZ = 16.0
LARGE_STD_MAX_LB = 20.0
DIVISOR_US = 139.0


@dataclass(frozen=True, slots=True)
class Dimensions:
    """包装尺寸（英寸）。🔴 FBA 按包装尺寸计费，不是本体尺寸。"""

    length: float
    width: float
    height: float

    def sorted_dims(self) -> Tuple[float, float, float]:
        """按最长/次长/最短重排（长度≠输入顺序）。"""
        a, b, c = sorted((self.length, self.width, self.height), reverse=True)
        return a, b, c

    @property
    def girth(self) -> float:
        """围长 = 最长边 + 2×(次长+最短)。"""
        l, w, h = self.sorted_dims()
        return l + 2 * (w + h)

    def volume(self, thin_edge_min: float = 0.0) -> float:
        """体积（in³）。thin_edge_min>0 时最薄边按该值计（bulky 2in 规则）。"""
        l, w, h = self.sorted_dims()
        return l * w * max(h, thin_edge_min)


@dataclass(frozen=True, slots=True)
class FeeBreakdown:
    """FBA 费用明细。"""

    segment: str
    billable_weight_lb: float
    actual_weight_lb: float
    volumetric_weight_lb: float
    base_fee: float
    surcharge: float
    total_fee: float
    is_low_price: bool
    is_peak: bool
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "segment": self.segment,
            "billable_weight_lb": round(self.billable_weight_lb, 3),
            "actual_weight_lb": round(self.actual_weight_lb, 3),
            "volumetric_weight_lb": round(self.volumetric_weight_lb, 3),
            "base_fee": round(self.base_fee, 2),
            "surcharge": round(self.surcharge, 2),
            "total_fee": round(self.total_fee, 2),
            "is_low_price": self.is_low_price,
            "is_peak": self.is_peak,
            "notes": list(self.notes),
        }


def _lookup_fee(table: List[Tuple[float, float]], weight_lb: float) -> float:
    """按计费重量查费率表（取第一个 >= 重量的档）。"""
    for limit, fee in table:
        if weight_lb <= limit + 1e-9:
            return fee
    # 超表：按最后一档 + 超出部分线性外推（超大件兜底）
    last_limit, last_fee = table[-1]
    per_lb = last_fee / last_limit
    return round(last_fee + (weight_lb - last_limit) * per_lb, 2)


def classify_segment(dims: Dimensions, weight_lb: float) -> str:
    """判定尺寸分段。返回与官方文案一致的段名（FILTER 匹配依赖文案）。

    官方段名：
    - 小号标准 / 大号标准
    - 小号大件（Small bulky）
    - 大号大件（Large bulky）
    - 超大件（Extra oversize）
    """
    l, w, h = dims.sorted_dims()
    girth = dims.girth

    # 标准尺寸：三边都在界限内且重量达标
    if l <= SMALL_STD[0] and w <= SMALL_STD[1] and h <= SMALL_STD[2]:
        if weight_lb * 16 <= SMALL_STD_MAX_OZ:
            return "小号标准"
    if l <= LARGE_STD[0] and w <= LARGE_STD[1] and h <= LARGE_STD[2]:
        if weight_lb <= LARGE_STD_MAX_LB:
            return "大号标准"

    # 大件：围长超限或超尺寸直接超大件
    if girth > MAX_GIRTH or weight_lb > MAX_WEIGHT_LB:
        return "超大件"
    if l <= SMALL_BULKY[0] and w <= SMALL_BULKY[1] and h <= SMALL_BULKY[2]:
        return "小号大件"
    if l <= LARGE_BULKY[0] and w <= LARGE_BULKY[1] and h <= LARGE_BULKY[2]:
        return "大号大件"
    return "超大件"


def calculate_fba_fee(
    length_in: float,
    width_in: float,
    height_in: float,
    weight_lb: float,
    price: Optional[float] = None,
    is_peak: bool = False,
    is_low_price: Optional[bool] = None,
) -> FeeBreakdown:
    """计算美国站 FBA 配送费。

    Args:
        length_in/width_in/height_in: 包装尺寸（英寸）
        weight_lb: 实重（磅）
        price: 售价（用于低价判定）
        is_peak: 是否旺季（10/1–12/31）
        is_low_price: 显式指定低价档；None 时按 price < $28 自动判定
    """
    dims = Dimensions(length_in, width_in, height_in)
    segment = classify_segment(dims, weight_lb)

    # 🔴 体积重：US = in³/139；bulky 最薄边按 2in 计
    if segment in ("小号大件", "大号大件", "超大件"):
        vol = dims.volume(thin_edge_min=2.0)
        notes = ["大件最薄边按 2 英寸计体积重"]
    else:
        vol = dims.volume()
        notes = []

    volumetric = vol / DIVISOR_US
    # 🔴 实重 ∧ 体积重两个条件分段，max 只用于计费
    billable = max(weight_lb, volumetric)

    is_bulky = segment in ("小号大件", "大号大件", "超大件")
    # 🔴 低价表只对大件有折扣，标准尺寸与标准表同价
    low_price = (price is not None and price < US_LOW_PRICE_THRESHOLD) if is_low_price is None else is_low_price
    effective_low = low_price and is_bulky

    if is_bulky:
        table = BULKY_FEE_PEAK if is_peak else BULKY_FEE_OFFPEAK
        base = _lookup_fee(table, billable)
        if effective_low:
            base = max(0.0, base - LOW_PRICE_BULKY_DISCOUNT)
            notes.append(f"低价大件优惠 -${LOW_PRICE_BULKY_DISCOUNT:.2f}")
    else:
        table = STANDARD_FEE_PEAK if is_peak else STANDARD_FEE_OFFPEAK
        base = _lookup_fee(table, billable)

    surcharge = round(base * US_SURCHARGE_RATE, 2)
    total = round(base + surcharge, 2)

    return FeeBreakdown(
        segment=segment,
        billable_weight_lb=billable,
        actual_weight_lb=weight_lb,
        volumetric_weight_lb=volumetric,
        base_fee=round(base, 2),
        surcharge=surcharge,
        total_fee=total,
        is_low_price=effective_low,
        is_peak=is_peak,
        notes=notes,
    )


def estimate_profit(
    price: float,
    fee: FeeBreakdown,
    purchase_cost: Optional[float] = None,
    freight: Optional[float] = None,
    referral_rate: float = 0.15,
) -> Dict[str, Any]:
    """利润预估（售价 - 佣金 - FBA - 采购 - 头程）。

    🔴 采购价未知时只给出「不含采购/头程」的毛利润，不瞎猜。
    """
    referral = round(price * referral_rate, 2)
    gross = round(price - referral - fee.total_fee, 2)
    net = None
    if purchase_cost is not None:
        net = round(gross - purchase_cost - (freight or 0.0), 2)
    return {
        "price": price,
        "referral_fee": referral,
        "fba_fee": fee.total_fee,
        "gross_profit": gross,
        "gross_margin": round(gross / price * 100, 1) if price else None,
        "purchase_cost": purchase_cost,
        "freight": freight,
        "net_profit": net,
        "net_margin": round(net / price * 100, 1) if (net is not None and price) else None,
    }
