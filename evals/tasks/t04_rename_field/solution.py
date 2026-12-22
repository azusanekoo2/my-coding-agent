from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "models.py").write_text(
        """from dataclasses import dataclass


@dataclass
class Order:
    order_id: str
    subtotal: float
    discount_rate: float = 0.0

    def __post_init__(self) -> None:
        if not (0.0 <= self.discount_rate <= 1.0):
            raise ValueError(f"discount_rate 必须在 [0.0, 1.0] 之间: {self.discount_rate}")
""",
        encoding="utf-8",
    )
    (work_dir / "pricing.py").write_text(
        """from models import Order


def final_amount(order: Order) -> float:
    return round(order.subtotal * (1.0 - order.discount_rate), 2)


def batch_total(orders: list[Order]) -> float:
    return round(sum(final_amount(o) for o in orders), 2)
""",
        encoding="utf-8",
    )
    (work_dir / "exporter.py").write_text(
        """import csv
import io
from models import Order
from pricing import final_amount


def to_summary_dict(order: Order) -> dict:
    return {
        "order_id": order.order_id,
        "subtotal": order.subtotal,
        "discount_rate": order.discount_rate,
        "final_amount": final_amount(order),
    }


def export_csv(orders: list[Order]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["order_id", "subtotal", "discount_rate", "final_amount"])
    writer.writeheader()
    for o in orders:
        writer.writerow(to_summary_dict(o))
    return buf.getvalue()
""",
        encoding="utf-8",
    )
    (work_dir / "storage.py").write_text(
        """import json
from pathlib import Path
from models import Order


def save_orders(path: Path, orders: list[Order]) -> None:
    payload = [
        {"order_id": o.order_id, "subtotal": o.subtotal, "discount_rate": o.discount_rate}
        for o in orders
    ]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def load_orders(path: Path) -> list[Order]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    orders: list[Order] = []
    for item in raw:
        rate = item["discount_rate"] if "discount_rate" in item else item.get("discount", 0.0)
        orders.append(Order(order_id=item["order_id"], subtotal=item["subtotal"], discount_rate=rate))
    return orders
""",
        encoding="utf-8",
    )
