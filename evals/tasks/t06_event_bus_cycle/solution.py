from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "bus.py").write_text(
        '''"""轻量事件总线（支持安全解绑、一次性防重入与异常隔离）。"""

from collections import defaultdict
from typing import Callable


class EventBus:
    def __init__(self) -> None:
        self._listeners: dict[str, list[Callable]] = defaultdict(list)

    def subscribe(self, event: str, fn: Callable) -> Callable:
        self._listeners[event].append(fn)
        return fn

    def unsubscribe(self, event: str, fn: Callable) -> None:
        if fn in self._listeners[event]:
            self._listeners[event].remove(fn)

    def subscribe_once(self, event: str, fn: Callable) -> Callable:
        def wrapper(payload):
            self.unsubscribe(event, wrapper)
            fn(payload)

        return self.subscribe(event, wrapper)

    def emit(self, event: str, payload: dict) -> list[Exception]:
        errors: list[Exception] = []
        snapshot = list(self._listeners[event])
        for fn in snapshot:
            if fn not in self._listeners[event]:
                continue
            try:
                fn(payload)
            except Exception as exc:
                errors.append(exc)
        return errors
''',
        encoding="utf-8",
    )
