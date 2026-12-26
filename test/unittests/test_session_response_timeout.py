"""The response-mode time limit is read from ``skills.converse.response_timeout``,
the block that ovos-config ships for the converse service."""
import time
from unittest import TestCase
from unittest.mock import patch

from ovos_bus_client.session import Session, UtteranceState

CONF = {"skills": {"converse": {"timeout": 300, "response_timeout": 42}},
        "converse": {}}


class TestResponseTimeoutKey(TestCase):
    def test_enable_response_mode_reads_skills_converse(self):
        with patch("ovos_bus_client.session.Configuration", return_value=CONF):
            before = time.time()
            s = Session()
            s.enable_response_mode("skill.a")
        ttl = s.response_mode["expires_at"] - before
        self.assertAlmostEqual(ttl, 42, delta=2)

    def test_legacy_utterance_states_reads_skills_converse(self):
        with patch("ovos_bus_client.session.Configuration", return_value=CONF):
            before = time.time()
            s = Session(session_id="sid", utterance_states={
                "skill.a": UtteranceState.RESPONSE.value})
        self.assertAlmostEqual(s.response_mode["expires_at"] - before, 42,
                               delta=2)

    def test_default_is_300(self):
        conf = {"skills": {"converse": {"timeout": 300}}}
        with patch("ovos_bus_client.session.Configuration", return_value=conf):
            before = time.time()
            s = Session()
            s.enable_response_mode("skill.a")
        self.assertAlmostEqual(s.response_mode["expires_at"] - before, 300,
                               delta=2)
