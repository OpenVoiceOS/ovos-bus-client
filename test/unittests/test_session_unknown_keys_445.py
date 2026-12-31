"""OVOS-SESSION-1 §2.4: Session.serialize keeps the unknown keys of a carrier."""
import unittest

from ovos_bus_client.message import Message
from ovos_bus_client.session import Session, SessionManager

CARRIER = {"session_id": "u1", "lang": "en-US", "zzz_unknown": {"a": 1}}


def msg(carrier):
    return Message("test", {}, {"session": carrier})


class TestUnknownKeys(unittest.TestCase):
    def test_round_trip(self):
        first = Session.deserialize(CARRIER).serialize()
        self.assertEqual(first["zzz_unknown"], {"a": 1})
        second = Session.deserialize(first).serialize()
        self.assertEqual(second, first)

    def test_manager_path(self):
        sess = SessionManager.get(msg(CARRIER))
        self.assertEqual(sess.serialize()["zzz_unknown"], {"a": 1})
        self.assertEqual(SessionManager._wire_dict(sess)["zzz_unknown"], {"a": 1})

    def test_values_carried_as_they_are(self):
        for value in ([1, "a"], 0, "", {"n": {"m": [1]}}):
            carrier = {"session_id": "u2", "zzz_unknown": value}
            outs = (Session.deserialize(carrier).serialize(),
                    SessionManager.get(msg(carrier)).serialize())
            for out in outs:
                self.assertEqual(out["zzz_unknown"], value)
                self.assertIs(type(out["zzz_unknown"]), type(value))

    def test_null_is_omitted_on_both_paths(self):
        carrier = {"session_id": "u2n", "zzz_unknown": None}
        self.assertNotIn("zzz_unknown", Session.deserialize(carrier).serialize())
        self.assertNotIn("zzz_unknown",
                         SessionManager.get(msg(carrier)).serialize())

    def test_manager_path_flag_change_wins(self):
        carrier = {"session_id": "u8", "is_speaking": True,
                   "zzz_unknown": {"a": 1}}
        sess = SessionManager.get(msg(carrier))
        sess.is_speaking = False
        for out in (sess.serialize(), SessionManager._wire_dict(sess)):
            self.assertIs(out["is_speaking"], False)
            self.assertEqual(out["zzz_unknown"], {"a": 1})

    def test_manager_path_outputs_are_isolated(self):
        sess = SessionManager.get(msg({"session_id": "u10",
                                       "zzz_unknown": {"a": [1]}}))
        sess.serialize()["zzz_unknown"]["a"].append(2)
        self.assertEqual(sess.serialize()["zzz_unknown"], {"a": [1]})

    def test_two_unknown_keys_and_registered_fields(self):
        carrier = {"session_id": "u3", "lang": "pt-PT", "site_id": "kitchen",
                   "zzz_one": 1, "zzz_two": [2]}
        out = Session.deserialize(carrier).serialize()
        self.assertEqual((out["zzz_one"], out["zzz_two"]), (1, [2]))
        self.assertEqual((out["session_id"], out["lang"], out["site_id"]),
                         ("u3", "pt-PT", "kitchen"))

    def test_stale_legacy_keys_do_not_win(self):
        carrier = {"session_id": "u4", "zzz_unknown": 1,
                   "active_handlers": [{"skill_id": "a.skill", "activated_at": 5.0}],
                   "active_skills": [["b.skill", 9.0]],
                   "response_mode": {"skill_id": "a.skill", "expires_at": 4102444800.0},
                   "utterance_states": {"b.skill": "response"}}
        out = SessionManager.get(msg(carrier)).serialize()
        self.assertEqual(out["active_skills"], [["a.skill", 5.0]])
        self.assertEqual(out["utterance_states"], {"a.skill": "response"})
        self.assertEqual(out["zzz_unknown"], 1)

    def test_no_unknown_key_keeps_the_dev_shape(self):
        # key set and fixed values as `Session.serialize()` gives on origin/dev
        sess = Session.deserialize({"session_id": "u5", "lang": "en-US"})
        out = sess.serialize()
        out.pop("touch_time", None)
        self.assertEqual(set(out), {
            "active_skills", "blacklisted_skills", "context", "date_format",
            "is_recording", "is_speaking", "lang", "pipeline", "session_id",
            "system_unit", "time_format", "utterance_states"})
        self.assertEqual(out["session_id"], "u5")
        self.assertEqual(out["lang"], "en-US")
        self.assertEqual(out["active_skills"], [])
        self.assertEqual(out["utterance_states"], {})
        self.assertEqual(out["context"], {"frame_stack": [], "timeout": 120})

    def test_malformed_field_omitted_unknown_kept(self):
        carrier = {"session_id": "u6", "lang": "en-US", "pipeline": 5,
                   "zzz_unknown": {"a": 1}}
        out = Session.deserialize(carrier).serialize()
        self.assertIsInstance(out["pipeline"], list)
        self.assertEqual(out["zzz_unknown"], {"a": 1})

    def test_sessions_do_not_share_extras(self):
        carrier = {"session_id": "u7", "zzz_unknown": {"a": [1]}}
        one = Session.deserialize(carrier)
        two = Session.deserialize(carrier)
        out = one.serialize()
        out["zzz_unknown"]["a"].append(2)
        self.assertEqual(one.serialize()["zzz_unknown"], {"a": [1]})
        self.assertEqual(two.serialize()["zzz_unknown"], {"a": [1]})
        self.assertEqual(carrier["zzz_unknown"], {"a": [1]})


if __name__ == "__main__":
    unittest.main()
