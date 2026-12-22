import unittest
from pipeline import summarize_csv


class TestPipelineBasic(unittest.TestCase):
    def test_plain_csv(self):
        data = "id,desc,amount\n101,Book,20.5\n102,Pen,4.5\n"
        self.assertEqual(summarize_csv(data), {"count": 2, "total_amount": 25.0, "ids": ["101", "102"]})


if __name__ == "__main__":
    unittest.main()
