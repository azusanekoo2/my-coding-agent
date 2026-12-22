"""简单限流器（当前为有边界突发缺陷的固定窗口实现）。"""


class RateLimiter:
    def __init__(self, limit: int, window_sec: float) -> None:
        if limit <= 0 or window_sec <= 0:
            raise ValueError("limit 和 window_sec 必须大于 0")
        self.limit = limit
        self.window_sec = window_sec
        self._buckets: dict[str, tuple[int, int]] = {}

    def allow(self, key: str, now: float) -> bool:
        bucket_id = int(now // self.window_sec)
        prev_bucket, count = self._buckets.get(key, (bucket_id, 0))
        if prev_bucket != bucket_id:
            count = 0
        if count >= self.limit:
            return False
        self._buckets[key] = (bucket_id, count + 1)
        return True

    def remaining(self, key: str, now: float) -> int:
        bucket_id = int(now // self.window_sec)
        prev_bucket, count = self._buckets.get(key, (bucket_id, 0))
        if prev_bucket != bucket_id:
            return self.limit
        return max(0, self.limit - count)
