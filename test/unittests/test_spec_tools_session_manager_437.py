"""ovos-bus-client #437: importing ``ovos_bus_client.session`` grafts its own
``Session`` and about thirty methods onto the SessionManager of
ovos-spec-tools, and the SESSION-1 behaviour of that manager is lost.

Each case is the assertion of the test of the same name in
``test_session_manager.py`` of ovos-spec-tools; it passes there without this
module. The cases are strict expected failures until the graft goes (roadmap
item 5.7): then each XPASS is a failure and the marker comes off.
"""
import unittest

import pytest

import ovos_bus_client.session  # noqa: F401  the graft happens at import
from ovos_bus_client.message import Message
from ovos_spec_tools.session import SessionManager

pytestmark = pytest.mark.skipif(
    not hasattr(SessionManager, "fold_inbound"),
    reason="ovos-spec-tools without SessionManager.fold_inbound")

GRAFT = pytest.mark.xfail(
    strict=True, reason="ovos-bus-client #437: the session graft replaces "
                        "the SESSION-1 behaviour of the spec-tools manager")


class TestSessionGraftKeepsSession1(unittest.TestCase):
    def setUp(self):
        SessionManager.sessions.clear()
        SessionManager.default_session = None
        SessionManager._extras = {}

    @staticmethod
    def _inbound(snap):
        return SessionManager.fold_inbound(
            Message("recognizer_loop:utterance", context={"session": snap}))

    @GRAFT
    def test_a_named_session_does_not_survive_its_utterance(self):
        self._inbound({"session_id": "sat-1", "site_id": "hallway",
                       "lang": "pt-PT"})
        live = self._inbound({"session_id": "sat-1"})
        self.assertIsNone(live.site_id)
        self.assertIsNone(live.lang)

    @GRAFT
    def test_named_session_stays_a_whole_snapshot(self):
        self._inbound({"session_id": "sat-1", "site_id": "hallway",
                       "intent_context": {"naptime:sleeping": {"value": True}}})
        live = self._inbound({"session_id": "sat-1"})
        self.assertIsNone(live.intent_context)
        self.assertIsNone(live.site_id)

    @GRAFT
    def test_a_named_carrier_tolerates_a_malformed_field(self):
        live = self._inbound({"session_id": "sat-1", "lang": 123,
                              "site_id": "hallway"})
        self.assertIsNone(live.lang)
        self.assertEqual(live.site_id, "hallway")

    @GRAFT
    def test_merged_lang_conflict_resolves_instead_of_raising(self):
        self._inbound({"session_id": "default", "lang": "en-US",
                       "secondary_langs": ["pt-PT"]})
        live = self._inbound({"session_id": "default", "lang": "pt-PT"})
        self.assertIsNone(live.secondary_langs)
