from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "limiter.py").write_text(
        '''"""精确滑动窗口限流器（支持单 Key 配额覆盖与重置）。"""

from collections import deque


class RateLimiter:
    def __init__(self, limit: int, window_sec: float) -> None:
        if limit <= 0 or window_sec <= 0:
            raise ValueError("limit 和 window_sec 必须大于 0")
        self.limit = limit
        self.window_sec = window_sec
        self._logs: dict[str, deque[float]] = {}
        self._overrides: dict[str, tuple[int, float]] = {}

    def _quota(self, key: str) -> tuple[int, float]:
        return self._overrides.get(key, (self.limit, self.window_sec))

    def _evict(self, key: str, now: float, window_sec: float) -> deque[float]:
        q = self._logs.setdefault(key, deque())
        cutoff = now - window_sec
        while q and q[0] <= cutoff:
            q.popleft()
        return q

    def set_override(self, key: str, limit: int, window_sec: float) -> None:
        if limit <= 0 or window_sec <= 0:
            raise ValueError("limit 和 window_sec 必须大于 0")
        self._overrides[key] = (limit, window_sec)

    def reset(self, key: str) -> None:
        self._logs.pop(key, None)

    def allow(self, key: str, now: float) -> bool:
        limit, window_sec = self._quota(key)
        q = self._evict(key, now, window_sec)
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def remaining(self, key: str, now: float) -> int:
        limit, window_sec = self._quota(key)
        q = self._evict(key, now, window_sec)
        return max(0, limit - len(q))
''',
        encoding="utf-8",
    )
