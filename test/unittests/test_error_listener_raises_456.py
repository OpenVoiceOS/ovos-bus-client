"""An error listener that raises does not recurse and does not end the receive loop."""

import asyncio
import gc
import json
import threading
import unittest
import warnings
from unittest.mock import MagicMock, patch

from ovos_utils.log import LOG

from ovos_bus_client.client import MessageBusClient
from ovos_bus_client.client.async_client import AsyncMessageBusClient


class _FakeWs:
    def __init__(self, frames):
        self._frames = list(frames)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._frames:
            return self._frames.pop(0)
        raise StopAsyncIteration


def _bus(frames):
    with patch("ovos_bus_client.client.async_client.load_message_bus_config") as cfg:
        cfg.return_value = MagicMock(host="localhost", port=8181, route="/core", ssl=False)
        bus = AsyncMessageBusClient()
    bus._connected.set()
    bus._ws = _FakeWs(frames)
    return bus


def _frame(topic, n):
    return json.dumps({"type": topic, "data": {"n": n}, "context": {}})


class TestAsyncErrorListenerRaises(unittest.IsolatedAsyncioTestCase):

    async def _run(self, bus):
        with patch.object(LOG, "error") as error, \
                patch.object(LOG, "exception") as exception:
            await bus._recv_loop()
            for _ in range(5):
                await asyncio.sleep(0)
        return error, exception

    async def _scenario(self, bad):
        bus = _bus([_frame("t.x", 1), _frame("t.y", 2)])
        seen, got, events = [], [], []
        exc = ZeroDivisionError("handler")

        def boom(m):
            raise exc

        bus.on("t.x", boom)
        bus.on("t.y", lambda m: got.append((m.msg_type, m.data)))
        bus.on("close", lambda *a: events.append("close"))
        bus.on("error", bad)
        bus.on("error", seen.append)
        error, exception = await self._run(bus)
        self.assertEqual(got, [("t.y", {"n": 2})])
        self.assertEqual(events, ["close"])
        self.assertEqual(exception.call_count, 0)
        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0], exc)
        return [c.kwargs["exc_info"] for c in error.call_args_list]

    async def test_sync_listener_raises(self):
        bad_exc = ValueError("bad listener")

        def bad(e):
            raise bad_exc

        logged = await self._scenario(bad)
        self.assertEqual(len(logged), 2)
        self.assertEqual([e for e in logged if e is bad_exc], [bad_exc])

    async def test_coroutine_listener_raises(self):
        bad_exc = ValueError("bad listener")

        async def bad(e):
            raise bad_exc

        logged = await self._scenario(bad)
        self.assertEqual(len(logged), 2)
        self.assertEqual([e for e in logged if e is bad_exc], [bad_exc])

    async def test_once_error_listener_runs_one_time(self):
        calls = []
        listener = lambda e: calls.append(e)
        bus = _bus([_frame("t.x", 1), _frame("t.x", 2)])

        def boom(m):
            raise RuntimeError("handler")

        bus.on("t.x", boom)
        bus.once("error", listener)
        await self._run(bus)
        self.assertEqual(len(calls), 1)
        self.assertNotIn(listener, bus.emitter.listeners("error"))

    async def test_once_coroutine_listener_that_raises_is_logged_one_time(self):
        calls = []
        bad_exc = ValueError("bad listener")

        async def bad(e):
            calls.append(e)
            raise bad_exc

        bus = _bus([_frame("t.x", 1), _frame("t.x", 2), _frame("t.y", 3)])
        got = []

        def boom(m):
            raise RuntimeError("handler")

        bus.on("t.x", boom)
        bus.on("t.y", lambda m: got.append(m.data["n"]))
        bus.once("error", bad)
        error, exception = await self._run(bus)
        self.assertEqual(got, [3])
        self.assertEqual(len(calls), 1)
        self.assertNotIn(bad, bus.emitter.listeners("error"))
        logged = [c.kwargs["exc_info"] for c in error.call_args_list]
        self.assertEqual([e for e in logged if e is bad_exc], [bad_exc])

    async def _awaitable_listener_scenario(self, make_awaitable):
        bus = _bus([])
        exc = RuntimeError("handler")
        bad_exc = ValueError("bad listener")
        calls = []
        bus.on("error", calls.append)
        bus.on("error", lambda e: make_awaitable(bad_exc))
        with patch.object(LOG, "error") as error:
            bus.emitter.emit("error", exc)
            for _ in range(20):
                await asyncio.sleep(0)
        self.assertEqual(calls, [exc])
        logged = [c.kwargs["exc_info"] for c in error.call_args_list]
        self.assertEqual([e for e in logged if e is bad_exc], [bad_exc])
        self.assertEqual(len(logged), 2)

    async def test_listener_returns_failing_future(self):
        def make(exc):
            fut = asyncio.get_running_loop().create_future()
            fut.set_exception(exc)
            return fut

        await self._awaitable_listener_scenario(make)

    async def test_listener_returns_failing_task(self):
        async def fail(exc):
            raise exc

        await self._awaitable_listener_scenario(
            lambda exc: asyncio.ensure_future(fail(exc)))

    async def test_handler_error_without_faulty_listener_is_logged_once(self):
        bus = _bus([_frame("t.x", 1), _frame("t.y", 2)])
        got = []
        exc = RuntimeError("boom")

        def boom(m):
            raise exc

        bus.on("t.x", boom)
        bus.on("t.y", lambda m: got.append(m.data["n"]))
        error, exception = await self._run(bus)
        self.assertEqual(got, [2])
        self.assertEqual(error.call_count, 1)
        self.assertIs(error.call_args.kwargs["exc_info"], exc)


def _sync_bus():
    with patch("ovos_bus_client.client.client.load_message_bus_config") as cfg:
        cfg.return_value = MagicMock(host="localhost", port=8181, route="/core", ssl=False)
        return MessageBusClient()


class TestSyncErrorListenerRaises(unittest.TestCase):

    def test_error_listener_raises(self):
        bus = _sync_bus()
        exc = ZeroDivisionError("handler")
        bad_exc = ValueError("bad listener")
        bad_calls, seen, threads = [], [], []

        def boom():
            raise exc

        def bad(e):
            bad_calls.append(e)
            threads.append(threading.current_thread())
            raise bad_exc

        bus.emitter.on("t.x", boom)
        bus.emitter.on("error", bad)
        bus.emitter.on("error", seen.append)
        with patch.object(LOG, "error") as error:
            bus.emitter.emit("t.x")
            bus.emitter.shutdown(wait=True)
        self.assertEqual(bad_calls, [exc])
        self.assertEqual(seen, [exc])
        self.assertEqual([c.kwargs["exc_info"] for c in error.call_args_list], [bad_exc])
        self.assertNotEqual(threads[0], threading.current_thread())

    def test_once_error_listener_runs_one_time(self):
        bus = _sync_bus()
        called = threading.Event()
        calls = []
        exc = RuntimeError("handler")

        def listener(e):
            calls.append(e)
            called.set()

        bus.emitter.once("error", listener)
        bus.emitter.emit("error", exc)
        self.assertTrue(called.wait(5))
        bus.emitter.shutdown(wait=True)
        self.assertEqual(calls, [exc])
        self.assertNotIn(listener, bus.emitter.listeners("error"))

    def test_coroutine_listener_adds_no_warning(self):
        bus = _sync_bus()
        called = threading.Event()

        async def listener(e):
            called.set()

        bus.emitter.on("error", listener)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            bus.emitter.emit("error", RuntimeError("handler"))
            bus.emitter.shutdown(wait=True)
            gc.collect()
        never_awaited = [str(w.message) for w in caught
                         if issubclass(w.category, RuntimeWarning)]
        self.assertEqual(len(never_awaited), 1)
        self.assertIn("listener", never_awaited[0])

    def test_error_without_listener_still_raises(self):
        bus = _sync_bus()
        with self.assertRaises(ZeroDivisionError):
            bus.emitter.emit("error", ZeroDivisionError("x"))
