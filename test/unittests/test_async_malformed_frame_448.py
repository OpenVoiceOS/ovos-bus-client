"""A malformed frame is dropped; the receive loop of AsyncMessageBusClient survives."""

import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from ovos_bus_client.client.async_client import AsyncMessageBusClient


class _FakeWs:
    def __init__(self, frames):
        self._frames = list(frames)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._frames:
            raise StopAsyncIteration
        return self._frames.pop(0)


def _bus(frames):
    with patch("ovos_bus_client.client.async_client.load_message_bus_config") as cfg:
        cfg.return_value = MagicMock(host="localhost", port=8181, route="/core", ssl=False)
        bus = AsyncMessageBusClient()
    bus._connected.set()
    bus._ws = _FakeWs(frames)
    return bus


def _frame(data, session=None):
    ctx = {} if session is None else {"session": session}
    return json.dumps({"type": "test.ok", "data": data, "context": ctx})


class TestMalformedFrame(unittest.IsolatedAsyncioTestCase):

    async def _run(self, frames):
        bus = _bus(frames)
        events = []
        bus.on("test.ok", lambda m: events.append(("ok", m.data)))
        bus.on("close", lambda *a: events.append(("close", bus._connected.is_set())))
        with patch("ovos_bus_client.client.async_client.LOG") as log, \
                patch("ovos_bus_client.client.client.LOG", log):
            await bus._recv_loop()
        return events, [c.args[0] % c.args[1:] for c in log.warning.call_args_list]

    async def test_malformed_frames_do_not_end_the_loop(self):
        events, warnings = await self._run([
            "not json", "[1, 2]", '{"data": {}}', '{"type": "a.b", "data": 5}',
            _frame({"n": 1}),
        ])
        self.assertEqual(events, [("ok", {"n": 1}), ("close", False)])
        self.assertEqual(len([w for w in warnings if "malformed" in w]), 4)
        self.assertEqual(len(warnings), 4)

    async def test_malformed_session_between_valid_frames(self):
        events, warnings = await self._run([
            _frame({"n": 1}), _frame({"n": 2}, session="not an object"), _frame({"n": 3}),
        ])
        self.assertEqual(events, [("ok", {"n": 1}), ("ok", {"n": 3}), ("close", False)])
        self.assertEqual(len(warnings), 1)
        self.assertIn("malformed session", warnings[0])

    async def test_invalid_utf8_bytes_frame_is_dropped(self):
        events, warnings = await self._run([b"\xff\xfe", _frame({"n": 1})])
        self.assertEqual(events, [("ok", {"n": 1}), ("close", False)])
        self.assertEqual(len(warnings), 1)
        self.assertIn("UTF-8", warnings[0])

    async def test_utf8_bytes_frame_is_delivered(self):
        events, warnings = await self._run([_frame({"n": "é"}).encode("utf-8")])
        self.assertEqual(events, [("ok", {"n": "é"}), ("close", False)])
        self.assertEqual(warnings, [])
