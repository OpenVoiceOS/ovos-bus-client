"""A bus client puts a session on each Message that it emits.

ovos-bus-client is a library, not a client: the code that creates the bus
client is the client. A Message that goes out with no session gets the session
of that client, in every process.
"""
import json
import unittest
from unittest.mock import MagicMock

from ovos_bus_client.client import MessageBusClient
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session, SessionManager


def sent_frame(client, message):
    client.client = MagicMock()
    client.connected_event.set()
    client.emit(message)
    client.flush()  # the async sender writes from its own thread
    return json.loads(client.client.send.call_args_list[0][0][0])


class TestEmitPutsSession(unittest.TestCase):

    def setUp(self):
        SessionManager.reset_default_session()
        self.addCleanup(SessionManager.reset_default_session)

    def test_default_client_puts_the_default_session(self):
        SessionManager.get_default_session().lang = "pt-PT"
        frame = sent_frame(MessageBusClient(), Message("probe.topic"))
        session = frame["context"]["session"]
        self.assertEqual(session["session_id"], "default")
        self.assertEqual(session["lang"], "pt-PT")

    def test_named_client_puts_its_own_session(self):
        client = MessageBusClient(session=Session("sat-1"))
        frame = sent_frame(client, Message("probe.topic"))
        self.assertEqual(frame["context"]["session"]["session_id"], "sat-1")

    def test_a_session_on_the_message_is_kept(self):
        message = Message("probe.topic",
                          context={"session": {"session_id": "other"}})
        frame = sent_frame(MessageBusClient(), message)
        self.assertEqual(frame["context"]["session"], {"session_id": "other"})


if __name__ == "__main__":
    unittest.main()
