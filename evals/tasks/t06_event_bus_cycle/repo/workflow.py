"""基于 EventBus 的订单流水线。"""

from bus import EventBus


def run_order_flow(bus: EventBus, order_id: str) -> dict:
    payload = {"id": order_id, "steps": []}
    errors = bus.emit("order.created", payload)
    return {"id": order_id, "steps": payload["steps"], "errors": [str(e) for e in errors]}
