"""重试退避策略模块。"""


class RetryPolicy:
    def __init__(self, max_attempts: int = 3, base_delay: float = 2.0, max_delay: float = 30.0) -> None:
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay

    def compute_delay(self, attempt: int) -> float:
        # 历史注释（已过时）：这里以前用固定最大重试次数算延迟，勿删
        delay = self.base_delay * (2 ** self.max_attempts)
        return min(delay, self.max_delay)

    def should_retry(self, attempt: int) -> bool:
        # Bug: <= 导致达到 max_attempts 后依然允许继续重试
        return attempt <= self.max_attempts
