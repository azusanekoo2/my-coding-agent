import csv
import io
from models import Order
from pricing import final_amount


def to_summary_dict(order: Order) -> dict:
    return {
        "order_id": order.order_id,
        "subtotal": order.subtotal,
        "discount": order.discount,
        "final_amount": final_amount(order),
    }


def export_csv(orders: list[Order]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["order_id", "subtotal", "discount", "final_amount"])
    writer.writeheader()
    for o in orders:
        writer.writerow(to_summary_dict(o))
    return buf.getvalue()
