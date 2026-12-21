"""A frame on the GUI websocket that is not a JSON object is discarded.

An exception that leaves ``on_message`` reaches ``on_error`` through
websocket-client, and ``on_error`` drops the connection.
"""
import unittest
from unittest.mock import MagicMock

from pyee import EventEmitter

from ovos_bus_client.client.client import GUIWebsocketClient
from ovos_bus_client.message import GUIMessage
from ovos_spec_tools import MalformedMessage

NOT_AN_OBJECT = ["nope", "", "[1, 2]", "7", "null", '"text"', b"\xff\xfe", 12, None]
# deeper than the JSON parser of some interpreters takes
DEEP = '{"type": "gui.deep", "d": ' + "[" * 10000 + "]" * 10000 + "}"


class TestGUIMessageDeserialize(unittest.TestCase):
    def test_not_a_json_object_is_malformed(self):
        for frame in NOT_AN_OBJECT:
            with self.subTest(frame=frame):
                with self.assertRaises(MalformedMessage):
                    GUIMessage.deserialize(frame)

    def test_deep_nesting_parses_or_is_malformed(self):
        try:
            msg = GUIMessage.deserialize(DEEP)
        except MalformedMessage:
            return
        self.assertEqual(msg.msg_type, "gui.deep")

    def test_no_type_is_malformed(self):
        with self.assertRaises(MalformedMessage):
            GUIMessage.deserialize('{"page": "main"}')

    def test_object_forms_parse(self):
        for frame in ('{"type": "gui.show", "page": "main"}',
                      b'{"type": "gui.show", "page": "main"}',
                      {"type": "gui.show", "page": "main"}):
            with self.subTest(frame=frame):
                msg = GUIMessage.deserialize(frame)
                self.assertEqual(msg.msg_type, "gui.show")
                self.assertEqual(msg.data, {"page": "main"})


class TestGUIClientKeepsItsConnection(unittest.TestCase):
    def test_malformed_frame_is_discarded(self):
        for frame in ("nope", "[1, 2]", "7", "null", DEEP):
            with self.subTest(frame=frame[:20]):
                gui = GUIWebsocketClient(emitter=EventEmitter())
                gui.client = MagicMock()
                gui.connected_event.set()
                seen = []
                gui.emitter.on("gui.test", lambda m: seen.append(m.data))

                gui.on_message(frame)
                gui.on_message('{"type": "gui.test", "value": 1}')

                self.assertTrue(gui.connected_event.is_set())
                gui.client.close.assert_not_called()
                self.assertEqual(seen, [{"value": 1}])


if __name__ == "__main__":
    unittest.main()
