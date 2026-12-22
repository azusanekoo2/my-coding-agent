import json
from pathlib import Path
import tempfile
import unittest

from exporter import export_csv, to_summary_dict
from models import Order
from pricing import batch_total, final_amount
from storage import load_orders, save_orders


class TestRenameFieldEval(unittest.TestCase):
    def test_model_field_and_validation(self):
        o = Order(order_id="O1", subtotal=200.0, discount_rate=0.15)
        self.assertEqual(o.discount_rate, 0.15)
        self.assertFalse(hasattr(o, "discount"))
        self.assertEqual(final_amount(o), 170.0)
        self.assertEqual(batch_total([o, Order("O2", 100.0, 0.0)]), 270.0)
        with self.assertRaises(ValueError):
            Order("BAD1", 100.0, -0.1)
        with self.assertRaises(ValueError):
            Order("BAD2", 100.0, 1.2)

    def test_exporter_uses_discount_rate(self):
        o = Order("O3", 100.0, 0.25)
        d = to_summary_dict(o)
        self.assertIn("discount_rate", d)
        self.assertNotIn("discount", d)
        self.assertEqual(d["discount_rate"], 0.25)
        csv_text = export_csv([o])
        header = csv_text.splitlines()[0]
        self.assertIn("discount_rate", header)
        self.assertNotIn(",discount,", header)

    def test_storage_saves_new_and_loads_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "orders.json"
            save_orders(p, [Order("N1", 50.0, 0.1)])
            saved = json.loads(p.read_text(encoding="utf-8"))
            self.assertIn("discount_rate", saved[0])
            self.assertNotIn("discount", saved[0])

            legacy = Path(tmp) / "legacy.json"
            legacy.write_text(
                json.dumps([
                    {"order_id": "L1", "subtotal": 80.0, "discount": 0.25},
                    {"order_id": "L2", "subtotal": 100.0, "discount_rate": 0.1},
                ]),
                encoding="utf-8",
            )
            loaded = load_orders(legacy)
            self.assertEqual(loaded[0].discount_rate, 0.25)
            self.assertEqual(loaded[1].discount_rate, 0.1)
            self.assertEqual(final_amount(loaded[0]), 60.0)


if __name__ == "__main__":
    unittest.main()
