import json
from pathlib import Path
from models import Order


def save_orders(path: Path, orders: list[Order]) -> None:
    payload = [
        {"order_id": o.order_id, "subtotal": o.subtotal, "discount": o.discount}
        for o in orders
    ]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def load_orders(path: Path) -> list[Order]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        Order(order_id=item["order_id"], subtotal=item["subtotal"], discount=item.get("discount", 0.0))
        for item in raw
    ]
