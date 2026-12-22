"""任务队列执行器。"""

from typing import Callable
from policy import RetryPolicy
from store import Job, JobStore


class Worker:
    def __init__(self, store: JobStore, policy: RetryPolicy, handler: Callable[[Job], None]) -> None:
        self.store = store
        self.policy = policy
        self.handler = handler

    def run_due(self, now: float) -> int:
        ran = 0
        for job in self.store.due_jobs(now):
            ran += 1
            job.attempts += 1
            try:
                self.handler(job)
                job.status = "DONE"
                job.last_error = ""
                job.history.append(f"ok@{now}")
            except Exception as exc:
                job.last_error = str(exc)
                job.history.append(f"err@{now}:{exc}")
                if self.policy.should_retry(job.attempts):
                    job.status = "RETRYING"
                    job.next_run_at = now + self.policy.compute_delay(job.attempts)
                else:
                    # Bug: 状态写错成了 FAILED 而不是 DEAD_LETTER
                    job.status = "FAILED"
        return ran
