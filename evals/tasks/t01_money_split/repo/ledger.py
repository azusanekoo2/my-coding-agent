"""简易账单按权重分账模块。"""

from decimal import Decimal


def split_bill(total_str: str, weights: list[int | float]) -> list[Decimal]:
    """按权重分摊金额（精确到分）。"""
    total = float(total_str)
    total_weight = sum(weights)
    shares: list[Decimal] = []
    for w in weights:
        part = round(total * (w / total_weight), 2)
        shares.append(Decimal(str(part)).quantize(Decimal("0.01")))
    return shares
