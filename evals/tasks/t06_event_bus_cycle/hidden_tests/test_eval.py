import unittest
from bus import EventBus
from handlers import make_audit_handler, make_failing_handler
from workflow import run_order_flow


class TestEventBusEval(unittest.TestCase):
    def test_unsubscribe_during_emit_does_not_skip_next(self):
        bus = EventBus()
        called = []

        def h1(p):
            called.append("h1")
            bus.unsubscribe("ev", h1)

        def h2(p):
            called.append("h2")

        def h3(p):
            called.append("h3")

        bus.subscribe("ev", h1)
        bus.subscribe("ev", h2)
        bus.subscribe("ev", h3)
        bus.emit("ev", {})
        self.assertEqual(called, ["h1", "h2", "h3"])

        # 第二次不再触发 h1
        called.clear()
        bus.emit("ev", {})
        self.assertEqual(called, ["h2", "h3"])

    def test_unsubscribe_later_listener_prevents_its_execution(self):
        bus = EventBus()
        called = []

        def h2(p):
            called.append("h2")

        def h1(p):
            called.append("h1")
            bus.unsubscribe("ev", h2)

        def h3(p):
            called.append("h3")

        bus.subscribe("ev", h1)
        bus.subscribe("ev", h2)
        bus.subscribe("ev", h3)
        bus.emit("ev", {})
        self.assertEqual(called, ["h1", "h3"])

    def test_subscribe_once_reentrant_no_recursion(self):
        bus = EventBus()
        count = {"n": 0}

        def once_fn(p):
            count["n"] += 1
            bus.emit("reenter", p)

        bus.subscribe_once("reenter", once_fn)
        errs = bus.emit("reenter", {})
        self.assertEqual(errs, [])
        self.assertEqual(count["n"], 1)

    def test_exception_isolation_in_workflow(self):
        bus = EventBus()
        audit_log = []
        bus.subscribe("order.created", lambda p: p["steps"].append("s1"))
        bus.subscribe("order.created", make_failing_handler("db_timeout"))
        bus.subscribe("order.created", make_audit_handler(audit_log))
        bus.subscribe("order.created", lambda p: p["steps"].append("s2"))

        res = run_order_flow(bus, "ORD-9")
        self.assertEqual(res["steps"], ["s1", "s2"])
        self.assertEqual(audit_log, ["audit:ORD-9"])
        self.assertEqual(res["errors"], ["db_timeout"])


if __name__ == "__main__":
    unittest.main()
