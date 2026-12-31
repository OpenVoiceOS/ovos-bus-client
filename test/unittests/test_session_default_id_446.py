"""OVOS-SESSION-1 §2.1, §3.1: a carrier with no usable session_id resolves to "default"."""
import unittest

from ovos_bus_client.client import MessageBusClient
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session, SessionManager


class TestDeserializeDefaultId(unittest.TestCase):
    def setUp(self):
        SessionManager.sessions.pop("default", None)
        SessionManager.bus = None

    def test_carrier_without_usable_id(self):
        for carrier in ({}, {"lang": "en-US"}, {"session_id": None},
                        {"session_id": ""}, None):
            with self.subTest(carrier=carrier):
                self.assertEqual(Session.deserialize(carrier).session_id,
                                 "default")

    def test_explicit_id_is_kept(self):
        self.assertEqual(Session.deserialize({"session_id": "abc"}).session_id,
                         "abc")

    def test_other_fields_are_kept(self):
        sess = Session.deserialize({"lang": "pt-PT"})
        self.assertEqual((sess.session_id, sess.lang), ("default", "pt-PT"))

    def test_constructor_keeps_a_fresh_id(self):
        first, second = Session(), Session()
        self.assertNotEqual(first.session_id, "default")
        self.assertNotEqual(first.session_id, second.session_id)

    def test_from_message_matches_manager(self):
        message = Message("a.b", {}, {"session": {}})
        self.assertEqual(Session.from_message(message).session_id, "default")
        self.assertEqual(SessionManager.get(message).session_id, "default")

    def test_deserialize_does_not_write_the_store(self):
        before = SessionManager.get_default_session().lang
        Session.deserialize({"lang": "xx-XX"})
        self.assertEqual(SessionManager.get_default_session().lang, before)


class TestInboundWithoutId(unittest.TestCase):
    def setUp(self):
        SessionManager.sessions.pop("default", None)
        SessionManager.bus = None
        self.default = SessionManager.get_default_session()
        self.default.lang = "en-US"

    def test_session_sync_folds_into_default(self):
        SessionManager.handle_session_sync(
            Message("ovos.session.sync", {"session": {"lang": "xx-XX"}}))
        self.assertEqual(SessionManager.get_default_session().lang, "xx-XX")
        self.assertEqual(list(SessionManager.sessions), ["default"])

    def test_default_session_update_folds_into_default(self):
        message = Message("ovos.session.update_default",
                          {"session_data": {"lang": "xx-XX"}})
        MessageBusClient.on_default_session_update(None, message)
        self.assertEqual(SessionManager.get_default_session().lang, "xx-XX")
        self.assertEqual(list(SessionManager.sessions), ["default"])


if __name__ == "__main__":
    unittest.main()
