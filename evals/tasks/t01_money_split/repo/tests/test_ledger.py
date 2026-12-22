import unittest
from decimal import Decimal
from ledger import split_bill


class TestLedgerBasic(unittest.TestCase):
    def test_even_split(self):
        self.assertEqual(split_bill("100.00", [1, 1]), [Decimal("50.00"), Decimal("50.00")])


if __name__ == "__main__":
    unittest.main()
