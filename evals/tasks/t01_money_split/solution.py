from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "ledger.py").write_text(
        '''"""简易账单按权重分账模块（Decimal + 最大余数法）。"""

from decimal import Decimal, InvalidOperation


def split_bill(total_str: str, weights: list[int | float | Decimal]) -> list[Decimal]:
    """按权重分摊金额（精确到分，采用最大余数法保证总和严格相等）。"""
    try:
        total = Decimal(str(total_str))
    except InvalidOperation as exc:
        raise ValueError(f"非法金额: {total_str}") from exc
    if total < 0:
        raise ValueError("总金额不能为负数")
    if not weights:
        raise ValueError("权重列表不能为空")

    dec_weights: list[Decimal] = []
    for w in weights:
        dw = Decimal(str(w))
        if dw < 0:
            raise ValueError("权重不能为负数")
        dec_weights.append(dw)

    total_weight = sum(dec_weights, Decimal("0"))
    if total_weight <= 0:
        raise ValueError("权重之和必须大于 0")

    total_cents = int((total * 100).to_integral_exact())
    base_cents: list[int] = []
    remainders: list[tuple[Decimal, int]] = []

    for idx, dw in enumerate(dec_weights):
        exact = Decimal(total_cents) * dw / total_weight
        floor_val = int(exact)
        base_cents.append(floor_val)
        remainders.append((exact - Decimal(floor_val), idx))

    leftover = total_cents - sum(base_cents)
    remainders.sort(key=lambda item: (-item[0], item[1]))
    for i in range(leftover):
        _, target_idx = remainders[i]
        base_cents[target_idx] += 1

    return [(Decimal(c) / Decimal("100")).quantize(Decimal("0.01")) for c in base_cents]
''',
        encoding="utf-8",
    )
