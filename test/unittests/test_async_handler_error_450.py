"""A handler that raises does not end the receive loop of AsyncMessageBusClient."""

import asyncio
import json
import unittest
from unittest.mock import MagicMock, patch

from ovos_bus_client.client.async_client import AsyncMessageBusClient


class _FakeWs:
    def __init__(self, frames, error=None):
        self._frames = list(frames)
        self._error = error

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._frames:
            return self._frames.pop(0)
        if self._error:
            raise self._error
        raise StopAsyncIteration


def _bus(frames, error=None):
    with patch("ovos_bus_client.client.async_client.load_message_bus_config") as cfg:
        cfg.return_value = MagicMock(host="localhost", port=8181, route="/core", ssl=False)
        bus = AsyncMessageBusClient()
    bus._connected.set()
    bus._ws = _FakeWs(frames, error)
    return bus


def _frame(topic, n):
    return json.dumps({"type": topic, "data": {"n": n}, "context": {}})


class TestHandlerError(unittest.IsolatedAsyncioTestCase):

    async def _run(self, bus):
        with patch("ovos_bus_client.client.async_client.LOG") as log:
            await bus._recv_loop()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        return log

    async def test_plain_handler_raises_on_every_frame(self):
        bus = _bus([_frame("t.x", 1), _frame("t.x", 2)])
        calls = []

        def boom(m):
            calls.append(m.data["n"])
            raise RuntimeError("boom")

        bus.on("t.x", boom)
        log = await self._run(bus)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(log.error.call_count, 2)
        self.assertIsInstance(log.error.call_args.kwargs["exc_info"], RuntimeError)

    async def test_second_handler_of_the_topic_is_served(self):
        bus = _bus([_frame("t.x", 1), _frame("t.x", 2)])
        got = []

        def boom(m):
            raise RuntimeError("boom")

        bus.on("t.x", boom)
        bus.on("t.x", lambda m: got.append(m.data["n"]))
        await self._run(bus)
        self.assertEqual(got, [1, 2])

    async def test_other_topic_after_the_failing_frame(self):
        bus = _bus([_frame("t.x", 1), _frame("t.y", 2)])
        got = []

        def boom(m):
            raise RuntimeError("boom")

        bus.on("t.x", boom)
        bus.on("t.y", lambda m: got.append(m.data["n"]))
        await self._run(bus)
        self.assertEqual(got, [2])

    async def test_async_handler_raises(self):
        bus = _bus([_frame("t.x", 1), _frame("t.x", 2)])
        calls = []

        async def boom(m):
            calls.append(m.data["n"])
            raise RuntimeError("boom")

        bus.on("t.x", boom)
        log = await self._run(bus)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(log.error.call_count, 2)

    async def test_caller_error_listener_gets_the_exception(self):
        bus = _bus([_frame("t.x", 1), _frame("t.x", 2)])
        exc = RuntimeError("boom")
        seen = []

        def boom(m):
            raise exc

        bus.on("t.x", boom)
        bus.on("error", seen.append)
        await self._run(bus)
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(e is exc for e in seen))

    async def test_once_handler_raises(self):
        bus = _bus([_frame("t.x", 1), _frame("t.y", 2)])
        got = []

        def boom(m):
            raise RuntimeError("boom")

        bus.once("t.x", boom)
        bus.on("t.y", lambda m: got.append(m.data["n"]))
        await self._run(bus)
        self.assertEqual(got, [2])

    async def test_transport_error_still_ends_the_loop_with_one_close(self):
        bus = _bus([_frame("t.x", 1)], error=RuntimeError("transport fault"))
        events = []
        bus.on("close", lambda *a: events.append("close"))
        bus.on("t.x", lambda m: events.append("x"))
        log = await self._run(bus)
        self.assertEqual(events, ["x", "close"])
        self.assertEqual(log.exception.call_count, 1)
        self.assertFalse(bus._connected.is_set())
