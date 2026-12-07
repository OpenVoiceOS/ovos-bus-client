"""AsyncMessageCollector collects an answer on either spelling of a migrated topic.

Frames are driven through the receive path of the bus, as a messagebus
delivers them. The sync MessageCollector is the reference for the case of one
handler that answers on both spellings.
"""
import asyncio
import json
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from ovos_bus_client.client.async_client import (AsyncMessageBusClient,
                                                 AsyncMessageCollector)
from ovos_bus_client.client.client import MessageBusClient
from ovos_bus_client.client.collector import MessageCollector
from ovos_bus_client.message import Message

LEGACY = "recognizer_loop:utterance"
SPEC = "ovos.utterance.handle"
PLAIN = "plain.topic"
TIMEOUTS = dict(min_timeout=0.05, max_timeout=0.3)


def _make_bus():
    with patch("ovos_bus_client.client.async_client.load_message_bus_config") as cfg:
        cfg.return_value = MagicMock(host="localhost", port=8181,
                                     route="/core", ssl=False)
        bus = AsyncMessageBusClient()
    bus._connected.set()
    bus._ws = AsyncMock()
    return bus


def _frames(collect_id, topic, handler="h1", result=42):
    return [
        {"type": topic + ".handling", "context": {},
         "data": {"query": collect_id, "handler": handler, "timeout": 1}},
        {"type": topic + ".response", "context": {},
         "data": {"query": collect_id, "handler": handler, "result": result}},
    ]


def _topics(bus, request_topic):
    pairs = [request_topic]
    other = SPEC if request_topic == LEGACY else LEGACY
    if request_topic != PLAIN:
        pairs.append(other)
    return [t + s for t in pairs for s in (".handling", ".response")]


class TestAsyncCollectorSpellings(unittest.IsolatedAsyncioTestCase):

    async def _collect(self, request_topic, answers):
        """answers: list of (topic, handler, result) the handlers send."""
        bus = _make_bus()
        col = AsyncMessageCollector(bus, Message(request_topic), **TIMEOUTS)

        async def answer():
            await asyncio.sleep(0.01)
            for topic, handler, result in answers:
                for frame in _frames(col.collect_id, topic, handler, result):
                    await bus._on_message(json.dumps(frame))

        task = asyncio.ensure_future(answer())
        out = await col.collect()
        await task
        return [m.data["result"] for m in out]

    async def test_answer_on_request_spelling(self):
        self.assertEqual(await self._collect(LEGACY, [(LEGACY, "h1", 42)]), [42])

    async def test_answer_on_counterpart_spelling(self):
        self.assertEqual(await self._collect(LEGACY, [(SPEC, "h1", 42)]), [42])

    async def test_spec_request_legacy_answer(self):
        self.assertEqual(await self._collect(SPEC, [(LEGACY, "h1", 42)]), [42])

    async def test_one_handler_on_both_spellings_matches_sync(self):
        answers = [(LEGACY, "h1", 42), (SPEC, "h1", 42)]
        expected = self._sync_results(LEGACY, answers)
        self.assertEqual(expected, [42])
        self.assertEqual(await self._collect(LEGACY, answers), expected)

    async def test_topic_without_counterpart(self):
        bus = _make_bus()
        col = AsyncMessageCollector(bus, Message(PLAIN), **TIMEOUTS)
        col._setup()
        count = sum(len(bus.emitter.listeners(t))
                    for t in (PLAIN + ".handling", PLAIN + ".response",
                              LEGACY + ".handling", SPEC + ".handling"))
        col._teardown()
        self.assertEqual(count, 2)
        self.assertEqual(await self._collect(PLAIN, [(PLAIN, "h1", 42)]), [42])

    async def test_teardown_leaves_no_listener(self):
        bus = _make_bus()
        topics = _topics(bus, LEGACY)
        self.assertEqual(len(topics), 4)
        before = [len(bus.emitter.listeners(t)) for t in topics]
        col = AsyncMessageCollector(bus, Message(LEGACY), **TIMEOUTS)

        async def answer():
            await asyncio.sleep(0.01)
            for frame in _frames(col.collect_id, SPEC):
                await bus._on_message(json.dumps(frame))

        task = asyncio.ensure_future(answer())
        await col.collect()
        await task
        self.assertEqual([len(bus.emitter.listeners(t)) for t in topics], before)

    @staticmethod
    def _sync_results(request_topic, answers):
        bus = MessageBusClient()
        bus._send = lambda message: None
        col = MessageCollector(bus, Message(request_topic), **TIMEOUTS)

        def answer():
            for topic, handler, result in answers:
                for frame in _frames(col.collect_id, topic, handler, result):
                    bus.on_message(json.dumps(frame))

        timer = threading.Timer(0.01, answer)
        timer.start()
        out = col.collect()
        timer.join()
        return [m.data["result"] for m in out]


if __name__ == "__main__":
    unittest.main()
