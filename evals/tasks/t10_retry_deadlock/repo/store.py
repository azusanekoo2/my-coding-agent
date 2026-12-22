"""内存任务存储。"""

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
        # Bug: 未检查 next_run_at <= now 且把 DEAD_LETTER 以外的非 DONE 全捞出来
        return [
            j
            for j in self._jobs.values()
            if j.status in ("PENDING", "RETRYING")
        ]

    def by_status(self, status: str) -> list[Job]:
        return [j for j in self._jobs.values() if j.status == status]
