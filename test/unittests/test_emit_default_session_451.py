"""OVOS-SESSION-2 §6.4, §6.5: what a client puts on the wire as ``context.session``.

A default-session client adds no session to a Message that has none, except
in the process that owns the default store (§3.2). A client that owns a named
session adds its own. A Message that holds a ``session`` key is sent unchanged.
The assertions read the parsed frame, not the Message.
"""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from ovos_bus_client.client import MessageBusClient
from ovos_bus_client.client.async_client import AsyncMessageBusClient
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session, SessionManager

OTHER = Session("other-id", lang="de-de").serialize()


def sync_frames(client, message):
    client.client = MagicMock()
    client.connected_event.set()
    client.emit(message)
    client.flush()  # the async sender writes from its own thread
    return [json.loads(c[0][0]) for c in client.client.send.call_args_list]


def async_frames(session, message):
    with patch("ovos_bus_client.client.async_client.load_message_bus_config") as cfg:
        cfg.return_value = MagicMock(host="localhost", port=8181,
                                     route="/core", ssl=False)
        bus = AsyncMessageBusClient(session=session)
    bus._connected.set()
    bus._ws = AsyncMock()
    asyncio.run(bus.emit(message))
    return [json.loads(c[0][0]) for c in bus._ws.send.call_args_list]


def sync_client(session=None):
    return MessageBusClient(session=session)


CLIENTS = {"sync": lambda s, m: sync_frames(sync_client(s), m),
           "async": async_frames}


class TestEmitSession(unittest.TestCase):
    def setUp(self):
        self._saved = dict(SessionManager.sessions)
        SessionManager.owns_default_session = False

    def tearDown(self):
        SessionManager.sessions = self._saved
        SessionManager.owns_default_session = False

    def test_default_client_adds_no_session(self):
        for name, frames in CLIENTS.items():
            with self.subTest(client=name):
                msg = Message("probe.topic")
                out = frames(None, msg)
                self.assertEqual(len(out), 1)
                self.assertNotIn("session", out[0]["context"])
                self.assertEqual(msg.context, {})

    def test_named_client_adds_its_session(self):
        for name, frames in CLIENTS.items():
            with self.subTest(client=name):
                out = frames(Session("abc"), Message("probe.topic"))
                self.assertEqual(out[0]["context"]["session"]["session_id"], "abc")

    def test_empty_session_is_sent_as_is(self):
        for name, frames in CLIENTS.items():
            for sess in (None, Session("abc")):
                with self.subTest(client=name, named=sess is not None):
                    out = frames(sess, Message("probe.topic", context={"session": {}}))
                    self.assertEqual(out[0]["context"]["session"], {})

    def test_foreign_session_is_sent_unchanged(self):
        for name, frames in CLIENTS.items():
            for sess in (None, Session("abc")):
                with self.subTest(client=name, named=sess is not None):
                    out = frames(sess, Message("probe.topic", context={"session": dict(OTHER)}))
                    self.assertEqual(out[0]["context"]["session"], OTHER)

    def test_intent_dispatch_and_twins_carry_no_session(self):
        for name, frames in CLIENTS.items():
            with self.subTest(client=name):
                out = frames(None, Message("my.skill:DoIntent", {"x": 1}))
                self.assertGreaterEqual(len(out), 2)
                for frame in out:
                    self.assertNotIn("session", frame["context"], frame["type"])

    def test_get_and_from_message_do_not_warn_on_absent_session(self):
        with patch("ovos_bus_client.session.LOG") as log:
            self.assertEqual(SessionManager.get(Message("x")).session_id, "default")
            self.assertEqual(Session.from_message(Message("x")).session_id, "default")
        log.warning.assert_not_called()

    def test_store_owner_adds_the_stored_default_session(self):
        SessionManager.owns_default_session = True
        SessionManager.get_default_session().lang = "pt-PT"
        for name, frames in CLIENTS.items():
            with self.subTest(client=name):
                out = frames(None, Message("probe.topic"))
                self.assertEqual(out[0]["context"]["session"]["session_id"], "default")
                self.assertEqual(out[0]["context"]["session"]["lang"], "pt-PT")

    def test_store_owner_keeps_a_session_the_message_holds(self):
        SessionManager.owns_default_session = True
        for name, frames in CLIENTS.items():
            for carrier in ({}, dict(OTHER)):
                with self.subTest(client=name, carrier=carrier):
                    out = frames(None, Message("probe.topic",
                                               context={"session": dict(carrier)}))
                    self.assertEqual(out[0]["context"]["session"], carrier)

    def test_store_owner_named_client_adds_its_own_session(self):
        SessionManager.owns_default_session = True
        for name, frames in CLIENTS.items():
            with self.subTest(client=name):
                out = frames(Session("abc"), Message("probe.topic"))
                self.assertEqual(out[0]["context"]["session"]["session_id"], "abc")

    def test_store_change_does_not_reach_the_wire(self):
        SessionManager.get_default_session().lang = "pt-PT"
        for name, frames in CLIENTS.items():
            with self.subTest(client=name):
                out = frames(None, Message("probe.topic"))
                self.assertNotIn("session", out[0]["context"])


if __name__ == "__main__":
    unittest.main()
