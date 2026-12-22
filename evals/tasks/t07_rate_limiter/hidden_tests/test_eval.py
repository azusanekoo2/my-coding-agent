import unittest
from limiter import RateLimiter


class TestRateLimiterEval(unittest.TestCase):
    def test_sliding_window_prevents_boundary_burst(self):
        rl = RateLimiter(limit=2, window_sec=10.0)
        self.assertTrue(rl.allow("u1", 9.0))
        self.assertTrue(rl.allow("u1", 9.5))
        # 10.1 距离 9.0 仅 1.1s，窗口内已有 2 次，必须拒绝
        self.assertFalse(rl.allow("u1", 10.1))
        self.assertEqual(rl.remaining("u1", 10.1), 0)
        # 被拒绝的请求不占配额：等到 19.0 时 9.0 过期，应立刻放行 1 次
        self.assertEqual(rl.remaining("u1", 19.0), 1)
        self.assertTrue(rl.allow("u1", 19.0))
        self.assertFalse(rl.allow("u1", 19.2))
        # 19.5 时 9.5 过期，再放行 1 次
        self.assertTrue(rl.allow("u1", 19.5))

    def test_per_key_override_and_reset(self):
        rl = RateLimiter(limit=2, window_sec=10.0)
        rl.set_override("vip", limit=4, window_sec=5.0)
        for t in (1.0, 2.0, 3.0, 4.0):
            self.assertTrue(rl.allow("vip", t))
        self.assertFalse(rl.allow("vip", 4.5))
        # 普通用户不受影响
        self.assertEqual(rl.remaining("normal", 4.5), 2)

        # reset 清空记录但保留 override
        rl.reset("vip")
        self.assertEqual(rl.remaining("vip", 4.6), 4)

        with self.assertRaises(ValueError):
            rl.set_override("bad", limit=0, window_sec=5.0)


if __name__ == "__main__":
    unittest.main()
