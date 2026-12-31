"""Iterating a MessageCollector yields the queued responses until the None sentinel."""
import threading
import unittest
from unittest.mock import MagicMock

from ovos_bus_client.client.collector import MessageCollector
from ovos_bus_client.message import Message


class TestCollectorIteration(unittest.TestCase):
    def test_next_returns_queued_message(self):
        c = MessageCollector(None, Message("x"), 1, 2)
        c.queue.put(Message("y"))
        self.assertEqual(next(c).msg_type, "y")

    def test_iteration_yields_responses_then_stops(self):
        c = MessageCollector(None, Message("x"), 1, 2)
        for t in ("a", "b"):
            c.queue.put(Message(t))
        c.queue.put(None)
        self.assertEqual([m.msg_type for m in c], ["a", "b"])

    def test_sentinel_raises_stop_iteration(self):
        c = MessageCollector(None, Message("x"), 1, 2)
        c.queue.put(None)
        with self.assertRaises(StopIteration):
            next(c)

    def test_later_next_calls_keep_raising_stop_iteration(self):
        c = MessageCollector(None, Message("x"), 1, 2)
        c.queue.put(None)
        for _ in range(3):
            self.assertEqual(_run(lambda: next(c)), StopIteration)

    def test_collect_without_handlers_ends_iteration(self):
        c = MessageCollector(MagicMock(), Message("x"), 0, 0.1)
        self.assertEqual(c.collect(), [])
        self.assertEqual(_run(lambda: list(c)), [])

    def test_handler_that_answers_before_the_next_registers(self):
        c = MessageCollector(MagicMock(), Message("x"), 0, 0.1)
        for i in range(3):
            data = {"query": c.collect_id, "handler": i, "timeout": 1}
            c._register_handler(Message("x.handling", data))
            c._receive_response(Message("x.response", data))
        c._wait_for_registered_handlers()
        self.assertEqual(_run(lambda: [m.data["handler"] for m in c]), [0, 1, 2])
        self.assertEqual(_run(lambda: next(c)), StopIteration)


def _run(func, timeout=5):
    """Run ``func`` on a thread so a hang fails the test instead of the suite."""
    out = []

    def target():
        try:
            out.append(func())
        except StopIteration as e:
            out.append(type(e))

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(timeout)
    assert not t.is_alive(), "call blocked"
    return out[0]


if __name__ == "__main__":
    unittest.main()
