import unittest
from pipeline import summarize_csv
from transform import parse_csv_records


class TestNoisyLogEval(unittest.TestCase):
    def test_bom_and_quoted_comma_csv(self):
        raw = '\ufeffid,desc,amount\n101,"Basic, Kit",10.10\n102,"Widget, ""Pro""",49.90\n'
        recs = parse_csv_records(raw)
        self.assertEqual(recs[0]["id"], "101")
        self.assertEqual(recs[0]["desc"], "Basic, Kit")
        self.assertEqual(recs[1]["desc"], 'Widget, "Pro"')
        summary = summarize_csv(raw)
        self.assertEqual(summary, {"count": 2, "total_amount": 60.0, "ids": ["101", "102"]})

    def test_empty_input(self):
        self.assertEqual(parse_csv_records(""), [])
        self.assertEqual(summarize_csv(""), {"count": 0, "total_amount": 0.0, "ids": []})


if __name__ == "__main__":
    unittest.main()
