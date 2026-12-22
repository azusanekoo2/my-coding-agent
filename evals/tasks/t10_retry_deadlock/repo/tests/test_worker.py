import unittest
from policy import RetryPolicy
from store import Job, JobStore
from worker import Worker


class TestWorkerBasic(unittest.TestCase):
    def test_success_job(self):
        store = JobStore()
        store.add(Job("j1", {"x": 1}, next_run_at=0.0))
        w = Worker(store, RetryPolicy(), lambda j: None)
        self.assertEqual(w.run_due(1.0), 1)
        self.assertEqual(store.get("j1").status, "DONE")


if __name__ == "__main__":
    unittest.main()
