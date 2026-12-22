import unittest
from table import Table


class TestTableBasic(unittest.TestCase):
    def test_where_order_limit(self):
        t = Table([{"k": "b", "v": 2}, {"k": "a", "v": 1}, {"k": "c", "v": 3}])
        out = t.where(lambda r: r["v"] >= 2).order_by("v", desc=True).limit(1).to_list()
        self.assertEqual(out, [{"k": "c", "v": 3}])


if __name__ == "__main__":
    unittest.main()
