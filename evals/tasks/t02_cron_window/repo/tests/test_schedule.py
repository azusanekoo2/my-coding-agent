import unittest
from datetime import datetime
from schedule import is_in_window


class TestScheduleBasic(unittest.TestCase):
    def test_daytime_window(self):
        # 2026-01-05 是周一 (weekday=0)
        self.assertTrue(is_in_window(datetime(2026, 1, 5, 10, 0), "09:00", "17:00", {0}))
        self.assertFalse(is_in_window(datetime(2026, 1, 5, 17, 0), "09:00", "17:00", {0}))


if __name__ == "__main__":
    unittest.main()
