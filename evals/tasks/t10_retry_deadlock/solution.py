from pathlib import Path


def apply_fix(work_dir: Path) -> None:
    (work_dir / "policy.py").write_text(
        '''"""重试退避策略模块。"""


class RetryPolicy:
    def __init__(self, max_attempts: int = 3, base_delay: float = 2.0, max_delay: float = 30.0) -> None:
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay

    def compute_delay(self, attempt: int) -> float:
        delay = self.base_delay * (2 ** max(0, attempt - 1))
        return min(delay, self.max_delay)

    def should_retry(self, attempt: int) -> bool:
        return attempt < self.max_attempts
''',
        encoding="utf-8",
    )
    (work_dir / "store.py").write_text(
        '''"""内存任务存储。"""

from dataclasses import dataclass, field


@dataclass
class Job:
    job_id: str
    payload: dict
    status: str = "PENDING"
    attempts: int = 0
    next_run_at: float = 0.0
    last_error: str = ""
    history: list[str] = field(default_factory=list)


class JobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def add(self, job: Job) -> None:
        self._jobs[job.job_id] = job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def due_jobs(self, now: float) -> list[Job]:
        return [
            j
            for j in self._jobs.values()
            if j.status in ("PENDING", "RETRYING") and j.next_run_at <= now
        ]

    def by_status(self, status: str) -> list[Job]:
        return [j for j in self._jobs.values() if j.status == status]
''',
        encoding="utf-8",
    )
    (work_dir / "worker.py").write_text(
        '''"""任务队列执行器。"""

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
                    job.status = "DEAD_LETTER"
        return ran
''',
        encoding="utf-8",
    )
