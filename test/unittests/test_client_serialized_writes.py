"""Concurrent emit() calls on one client write to the websocket one at a time.

websocket-client older than 1.1 does not lock writes unless a ping interval
is set, and run_forever() sets none: two threads inside send() interleave
their frames. The fake socket below detects overlapping send() calls the way
such a version would see them."""
import threading
import time
import unittest

from ovos_bus_client.client.client import GUIWebsocketClient, MessageBusClient
from ovos_bus_client.message import GUIMessage, Message

THREADS = 8
PER_THREAD = 5
JOIN_S = 20


class _OverlapSocket:
    def __init__(self):
        self.guard = threading.Lock()
        self.inflight = 0
        self.max_inflight = 0
        self.frames = []

    def send(self, frame):
        with self.guard:
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)
        time.sleep(0.005)  # a write that another thread can land inside
        with self.guard:
            self.inflight -= 1
            self.frames.append(frame)


def _hammer(bus, make):
    threads = [threading.Thread(
        target=lambda: [bus.emit(make()) for _ in range(PER_THREAD)],
        daemon=True) for _ in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(JOIN_S)
        assert not t.is_alive(), "emit() thread did not finish"


class TestSerializedWrites(unittest.TestCase):
    def _bus(self, cls):
        bus = cls()
        bus.client = _OverlapSocket()
        bus.started_running = True
        bus.connected_event.set()
        return bus

    def test_message_bus_client(self):
        bus = self._bus(MessageBusClient)
        _hammer(bus, lambda: Message("t.topic", {"n": 1}))
        self.assertTrue(bus.flush())
        self.assertEqual(bus.client.max_inflight, 1)
        self.assertGreaterEqual(len(bus.client.frames), THREADS * PER_THREAD)

    def test_gui_client(self):
        bus = self._bus(GUIWebsocketClient)
        _hammer(bus, lambda: GUIMessage("gui.t", n=1))
        self.assertTrue(bus.flush())
        self.assertEqual(bus.client.max_inflight, 1)
        self.assertEqual(len(bus.client.frames), THREADS * PER_THREAD)

    def test_instance_built_without_init_can_write(self):
        for cls, send, msg in (
                (MessageBusClient, lambda b, m: b._send(m), Message("t.topic")),
                (GUIWebsocketClient, lambda b, m: b.emit(m), GUIMessage("gui.t"))):
            with self.subTest(cls=cls.__name__):
                bus = cls.__new__(cls)
                bus.client = _OverlapSocket()
                bus.connected_event = threading.Event()
                bus.connected_event.set()
                send(bus, msg)
                self.assertEqual(len(bus.client.frames), 1)


if __name__ == "__main__":
    unittest.main()
