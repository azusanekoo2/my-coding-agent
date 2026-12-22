import unittest
from datetime import datetime
from schedule import is_in_window


class TestScheduleEval(unittest.TestCase):
    def test_overnight_without_weekday_filter(self):
        self.assertTrue(is_in_window(datetime(2026, 1, 5, 22, 0), "22:00", "06:00"))
        self.assertTrue(is_in_window(datetime(2026, 1, 5, 23, 59, 59), "22:00", "06:00"))
        self.assertTrue(is_in_window(datetime(2026, 1, 6, 0, 0), "22:00", "06:00"))
        self.assertTrue(is_in_window(datetime(2026, 1, 6, 5, 59), "22:00", "06:00"))
        self.assertFalse(is_in_window(datetime(2026, 1, 6, 6, 0), "22:00", "06:00"))
        self.assertFalse(is_in_window(datetime(2026, 1, 5, 21, 59), "22:00", "06:00"))

    def test_overnight_weekday_attribution(self):
        # 2026-01-05 周一(0), 2026-01-06 周二(1), 2026-01-04 周日(6)
        self.assertTrue(is_in_window(datetime(2026, 1, 5, 23, 0), "22:00", "06:00", {0}))
        self.assertTrue(is_in_window(datetime(2026, 1, 6, 2, 0), "22:00", "06:00", {0}))
        self.assertFalse(is_in_window(datetime(2026, 1, 5, 2, 0), "22:00", "06:00", {0}))
        # 周日(6) 开启的夜班延续到周一(0) 凌晨 03:00
        self.assertTrue(is_in_window(datetime(2026, 1, 5, 3, 0), "22:00", "06:00", {6}))
        self.assertFalse(is_in_window(datetime(2026, 1, 5, 6, 0), "22:00", "06:00", {6}))

    def test_full_day_equal_bounds(self):
        self.assertTrue(is_in_window(datetime(2026, 1, 5, 12, 0), "00:00", "00:00", {0}))
        self.assertFalse(is_in_window(datetime(2026, 1, 6, 12, 0), "00:00", "00:00", {0}))
        self.assertTrue(is_in_window(datetime(2026, 1, 6, 12, 0), "08:00", "08:00"))


if __name__ == "__main__":
    unittest.main()
