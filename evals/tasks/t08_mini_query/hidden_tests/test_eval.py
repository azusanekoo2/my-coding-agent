import unittest
from table import Table


class TestMiniQueryEval(unittest.TestCase):
    def test_group_by_aggregate_and_having_chain(self):
        rows = [
            {"dept": "eng", "salary": 100},
            {"dept": "eng", "salary": 200},
            {"dept": "eng", "salary": None},
            {"dept": "sales", "salary": 80},
            {"dept": "ops", "salary": None},
        ]
        res = (
            Table(rows)
            .group_by("dept")
            .aggregate(
                n="count",
                total="sum:salary",
                avg_sal="avg:salary",
                lo="min:salary",
                hi="max:salary",
            )
            .to_list()
        )
        self.assertEqual(
            res,
            [
                {"dept": "eng", "n": 3, "total": 300, "avg_sal": 150.0, "lo": 100, "hi": 200},
                {"dept": "sales", "n": 1, "total": 80, "avg_sal": 80.0, "lo": 80, "hi": 80},
                {"dept": "ops", "n": 1, "total": 0, "avg_sal": None, "lo": None, "hi": None},
            ],
        )

        filtered = (
            Table(rows)
            .group_by("dept")
            .aggregate(n="count", total="sum:salary")
            .having(lambda r: r["total"] >= 80)
            .order_by("total", desc=True)
            .to_list()
        )
        self.assertEqual(
            filtered,
            [
                {"dept": "eng", "n": 3, "total": 300},
                {"dept": "sales", "n": 1, "total": 80},
            ],
        )

    def test_empty_table_and_existing_regression(self):
        self.assertEqual(Table([]).group_by("dept").aggregate(n="count").to_list(), [])
        t = Table([{"a": 1, "b": 2}])
        self.assertEqual(t.select("a").to_list(), [{"a": 1}])


if __name__ == "__main__":
    unittest.main()
