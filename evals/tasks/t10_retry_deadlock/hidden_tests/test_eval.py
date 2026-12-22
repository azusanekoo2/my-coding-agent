import unittest
from policy import RetryPolicy
from store import Job, JobStore
from worker import Worker


class TestRetryDeadlockEval(unittest.TestCase):
    def test_exponential_backoff_schedule_and_dead_letter(self):
        store = JobStore()
        store.add(Job("j1", {}, next_run_at=10.0))
        policy = RetryPolicy(max_attempts=3, base_delay=2.0, max_delay=10.0)

        def always_fail(job):
            raise RuntimeError(f"boom-{job.attempts}")

        worker = Worker(store, policy, always_fail)

        # 未到时间不执行
        self.assertEqual(worker.run_due(9.9), 0)
        # 第 1 次尝试 (t=10.0) 失败 -> attempt=1 -> delay=2.0 -> next=12.0
        self.assertEqual(worker.run_due(10.0), 1)
        j = store.get("j1")
        self.assertEqual(j.status, "RETRYING")
        self.assertEqual(j.attempts, 1)
        self.assertEqual(j.next_run_at, 12.0)

        # t=11.5 尚未到退避时间，不得执行
        self.assertEqual(worker.run_due(11.5), 0)

        # 第 2 次尝试 (t=12.0) 失败 -> attempt=2 -> delay=4.0 -> next=16.0
        self.assertEqual(worker.run_due(12.0), 1)
        self.assertEqual(j.status, "RETRYING")
        self.assertEqual(j.attempts, 2)
        self.assertEqual(j.next_run_at, 16.0)

        # 第 3 次尝试 (t=16.0) 达到 max_attempts=3 -> 必须转入 DEAD_LETTER
        self.assertEqual(worker.run_due(16.0), 1)
        self.assertEqual(j.status, "DEAD_LETTER")
        self.assertEqual(j.attempts, 3)
        self.assertEqual(j.last_error, "boom-3")
        self.assertEqual(len(store.by_status("DEAD_LETTER")), 1)

        # 后续任意时刻都不再被执行（彻底无死循环）
        self.assertEqual(worker.run_due(100.0), 0)
        self.assertEqual(j.attempts, 3)

    def test_max_delay_cap_and_recovery_on_retry(self):
        policy = RetryPolicy(max_attempts=5, base_delay=3.0, max_delay=10.0)
        self.assertEqual(policy.compute_delay(1), 3.0)
        self.assertEqual(policy.compute_delay(2), 6.0)
        self.assertEqual(policy.compute_delay(3), 10.0)  # 12 被封顶为 10

        store = JobStore()
        store.add(Job("j2", {}, next_run_at=0.0))

        def fail_once(job):
            if job.attempts == 1:
                raise ValueError("temp")

        w = Worker(store, policy, fail_once)
        self.assertEqual(w.run_due(0.0), 1)
        self.assertEqual(store.get("j2").status, "RETRYING")
        self.assertEqual(w.run_due(3.0), 1)
        self.assertEqual(store.get("j2").status, "DONE")


if __name__ == "__main__":
    unittest.main()
