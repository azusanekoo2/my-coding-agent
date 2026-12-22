import unittest
from limiter import RateLimiter


class TestLimiterBasic(unittest.TestCase):
    def test_basic_allow_and_remaining(self):
        rl = RateLimiter(limit=2, window_sec=10.0)
        self.assertEqual(rl.remaining("u1", 1.0), 2)
        self.assertTrue(rl.allow("u1", 1.0))
        self.assertTrue(rl.allow("u1", 2.0))
        self.assertFalse(rl.allow("u1", 3.0))
        self.assertEqual(rl.remaining("u1", 3.0), 0)


if __name__ == "__main__":
    unittest.main()
