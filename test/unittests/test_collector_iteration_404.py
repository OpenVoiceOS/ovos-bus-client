"""Iterating a MessageCollector yields the queued responses until the None sentinel."""
import unittest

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


if __name__ == "__main__":
    unittest.main()
