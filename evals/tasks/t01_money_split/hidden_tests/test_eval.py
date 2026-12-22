import unittest
from decimal import Decimal
from ledger import split_bill


class TestLedgerEval(unittest.TestCase):
    def test_three_way_hamilton_tie_break(self):
        res = split_bill("100.00", [1, 1, 1])
        self.assertEqual(res, [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")])
        self.assertEqual(sum(res), Decimal("100.00"))

    def test_largest_remainder_order(self):
        # 1.00 按 [1, 2, 5] 权重 => 精确分: 12.5, 25.0, 62.5 分
        # 小数部分: 0.5, 0.0, 0.5 -> 余 1 分给下标 0 (并列按顺序优先)
        res = split_bill("1.00", [1, 2, 5])
        self.assertEqual(res, [Decimal("0.13"), Decimal("0.25"), Decimal("0.62")])
        self.assertEqual(sum(res), Decimal("1.00"))

    def test_remainder_gives_to_larger_fraction_later_index(self):
        # 0.05 按 [1, 2] => 精确分: 1.666..., 3.333... -> 0.666 > 0.333 => 0.02, 0.03
        # 0.04 按 [1, 2] => 精确分: 1.333..., 2.666... -> 下标1余数更大 => 0.01, 0.03
        self.assertEqual(split_bill("0.04", [1, 2]), [Decimal("0.01"), Decimal("0.03")])

    def test_zero_total_and_zero_weight_member(self):
        self.assertEqual(split_bill("0.00", [1, 2]), [Decimal("0.00"), Decimal("0.00")])
        self.assertEqual(split_bill("10.00", [0, 1, 1]), [Decimal("0.00"), Decimal("5.00"), Decimal("5.00")])

    def test_large_amount_no_float_drift(self):
        res = split_bill("999999999999.99", [1, 1, 1])
        self.assertEqual(sum(res), Decimal("999999999999.99"))

    def test_invalid_inputs_raise_value_error(self):
        with self.assertRaises(ValueError):
            split_bill("-1.00", [1, 1])
        with self.assertRaises(ValueError):
            split_bill("10.00", [])
        with self.assertRaises(ValueError):
            split_bill("10.00", [1, -2])
        with self.assertRaises(ValueError):
            split_bill("10.00", [0, 0])


if __name__ == "__main__":
    unittest.main()
