"""The session defaults of the library.

ovos-bus-client is a library, and it does not choose the default session for a
carrier. A carrier that names no id gets a private id. A Message with no
session at all is resolved by the reader (the orchestrator reads its default
session). A client puts a session on each Message that it emits.
"""
import json
import unittest
from unittest.mock import MagicMock

from ovos_bus_client.client import MessageBusClient
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session, SessionManager

NO_ID = ({}, {"lang": "pt-PT"}, {"session_id": None}, {"session_id": ""})


class TestCarrierWithNoId(unittest.TestCase):

    def test_deserialize_gives_a_private_id(self):
        for carrier in NO_ID:
            with self.subTest(carrier=carrier):
                first = Session.deserialize(dict(carrier)).session_id
                second = Session.deserialize(dict(carrier)).session_id
                self.assertNotEqual(first, "default")
                self.assertNotEqual(first, second)

    def test_from_message_gives_a_private_id(self):
        for carrier in ({}, {"lang": "pt-PT"}):
            with self.subTest(carrier=carrier):
                message = Message("probe.topic",
                                  context={"session": dict(carrier)})
                self.assertNotEqual(Session.from_message(message).session_id,
                                    "default")

    def test_a_named_id_is_kept(self):
        self.assertEqual(Session.deserialize({"session_id": "abc"}).session_id,
                         "abc")
        self.assertEqual(
            Session.deserialize({"session_id": "default"}).session_id,
            "default")

    def test_deserialize_does_not_write_the_default_session(self):
        SessionManager.reset_default_session()
        self.addCleanup(SessionManager.reset_default_session)
        before = SessionManager.get_default_session().lang
        Session.deserialize({"lang": "xx-XX"})
        self.assertEqual(SessionManager.get_default_session().lang, before)


class TestMessageWithNoSession(unittest.TestCase):

    def test_reader_gets_its_default_session(self):
        SessionManager.reset_default_session()
        self.addCleanup(SessionManager.reset_default_session)
        self.assertEqual(SessionManager.get(Message("probe.topic")).session_id,
                         "default")

    def test_default_client_puts_its_session_on_the_frame(self):
        SessionManager.reset_default_session()
        self.addCleanup(SessionManager.reset_default_session)
        client = MessageBusClient()
        client.client = MagicMock()
        client.connected_event.set()
        client.emit(Message("probe.topic"))
        client.flush()  # the async sender writes from its own thread
        frame = json.loads(client.client.send.call_args_list[0][0][0])
        self.assertEqual(frame["context"]["session"]["session_id"], "default")


if __name__ == "__main__":
    unittest.main()
