from dataclasses import dataclass


@dataclass
class Order:
    order_id: str
    subtotal: float
    discount: float = 0.0
