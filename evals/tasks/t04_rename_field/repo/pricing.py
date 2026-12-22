from models import Order


def final_amount(order: Order) -> float:
    return round(order.subtotal * (1.0 - order.discount), 2)


def batch_total(orders: list[Order]) -> float:
    return round(sum(final_amount(o) for o in orders), 2)
