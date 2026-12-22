"""业务事件处理器集合。"""


def make_audit_handler(log: list[str]):
    def _on_event(payload: dict) -> None:
        log.append(f"audit:{payload.get('id')}")

    return _on_event


def make_failing_handler(msg: str):
    def _on_event(payload: dict) -> None:
        raise RuntimeError(msg)

    return _on_event
