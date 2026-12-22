import unittest
from models import Order
from pricing import final_amount


class TestOrdersBasic(unittest.TestCase):
    def test_price(self):
        o = Order("A1", 100.0, 0.2)
        self.assertEqual(final_amount(o), 80.0)


if __name__ == "__main__":
    unittest.main()
