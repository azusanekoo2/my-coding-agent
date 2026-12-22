import unittest
from bus import EventBus


class TestBusBasic(unittest.TestCase):
    def test_basic_emit(self):
        bus = EventBus()
        seen = []
        bus.subscribe("ping", lambda p: seen.append(p["v"]))
        errs = bus.emit("ping", {"v": 1})
        self.assertEqual(seen, [1])
        self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
