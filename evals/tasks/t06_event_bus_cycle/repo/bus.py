"""轻量事件总线。"""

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
            fn(payload)
            self.unsubscribe(event, wrapper)

        return self.subscribe(event, wrapper)

    def emit(self, event: str, payload: dict) -> list[Exception]:
        for fn in self._listeners[event]:
            fn(payload)
        return []
