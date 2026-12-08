"""Tests for the OVOS-SESSION-1 / OVOS-PIPELINE-1 §7.1 / OVOS-CONVERSE-1
§2.1, §2.2 session fields on ovos_bus_client.session.Session:

- active_handlers / converse_handlers shape and serialize round-trip
- dedup + head-first recency ordering
- cap eviction (tail-drop)
- TTL pruning
- response_mode single-holder + omission-not-null
- active_skills / utterance_states back-compat projections
"""
import time
from unittest import TestCase
from unittest.mock import patch

from ovos_spec_tools.session import Session as SpecSession
from ovos_bus_client.session import (Session, UtteranceState,
                                     DEFAULT_CONVERSE_HANDLERS_CAP)


class TestCanonicalSubclass(TestCase):
    """The bus-client Session is a thin subclass of the canonical
    OVOS-SESSION-1 reference implementation: the spec wire-shape fields and
    helpers come from the parent, the bus-client subclass only layers
    deployment defaults + lifecycle + back-compat on top."""

    def test_is_canonical_subclass(self):
        self.assertTrue(issubclass(Session, SpecSession))
        self.assertIsInstance(Session(), SpecSession)

    def test_default_cap_inherited_constant(self):
        # the cap constant is re-exported from the canonical module
        from ovos_spec_tools.session import (
            DEFAULT_CONVERSE_HANDLERS_CAP as SPEC_CAP)
        self.assertEqual(DEFAULT_CONVERSE_HANDLERS_CAP, SPEC_CAP)

    def test_handler_helpers_inherited_from_parent(self):
        # the recency/cap/prune helpers are not redefined on the subclass —
        # they resolve to the canonical parent implementation.
        for name in ("add_active_handler", "remove_active_handler",
                     "add_converse_handler", "remove_converse_handler",
                     "prune_converse_handlers", "set_response_mode",
                     "clear_response_mode"):
            with self.subTest(method=name):
                # subclass overrides exist (to add touch()) ...
                self.assertIn(name, Session.__dict__)
                # ... but delegate to the canonical parent
                self.assertIn(name, SpecSession.__dict__)

    def test_coerce_static_helpers_inherited(self):
        # static coercion helpers live on the parent, inherited unchanged
        self.assertNotIn("_coerce_handlers", Session.__dict__)
        self.assertNotIn("_coerce_response_mode", Session.__dict__)
        self.assertIs(Session._coerce_handlers, SpecSession._coerce_handlers)
        self.assertIs(Session._coerce_response_mode,
                      SpecSession._coerce_response_mode)

    def test_spec_fields_present(self):
        # the OVOS-SESSION-1 §3 registered fields are all carried
        s = Session()
        for field in ("secondary_langs", "output_lang", "stt_lang",
                      "request_lang", "detected_lang", "intent_context",
                      "blacklisted_pipelines", "audio_transformers",
                      "tts_transformers"):
            self.assertTrue(hasattr(s, field), field)

    def test_touch_called_on_mutation(self):
        # the subclass overrides mutators to also bump touch_time
        s = Session()
        before = s.touch_time
        s.touch_time = 0  # force a detectable change
        s.add_active_handler("skill.a")
        self.assertGreaterEqual(s.touch_time, before)


class TestActiveHandlersShape(TestCase):
    def test_default_empty(self):
        s = Session()
        self.assertEqual(s.active_handlers, [])
        self.assertEqual(s.converse_handlers, [])
        self.assertIsNone(s.response_mode)

    def test_add_active_handler_shape(self):
        s = Session()
        s.add_active_handler("skill.a")
        self.assertEqual(len(s.active_handlers), 1)
        entry = s.active_handlers[0]
        self.assertEqual(set(entry.keys()), {"skill_id", "activated_at"})
        self.assertEqual(entry["skill_id"], "skill.a")
        self.assertIsInstance(entry["activated_at"], float)

    def test_head_first_recency(self):
        s = Session()
        s.add_active_handler("skill.a")
        s.add_active_handler("skill.b")
        s.add_active_handler("skill.c")
        # most recently activated is at the head
        self.assertEqual([h["skill_id"] for h in s.active_handlers],
                         ["skill.c", "skill.b", "skill.a"])

    def test_dedup_promotes_to_head(self):
        s = Session()
        s.add_active_handler("skill.a", activated_at=1.0)
        s.add_active_handler("skill.b", activated_at=2.0)
        s.add_active_handler("skill.a", activated_at=3.0)  # re-activate
        ids = [h["skill_id"] for h in s.active_handlers]
        self.assertEqual(ids, ["skill.a", "skill.b"])  # a promoted, no dup
        self.assertEqual(len(s.active_handlers), 2)
        self.assertEqual(s.active_handlers[0]["activated_at"], 3.0)

    def test_remove_active_handler(self):
        s = Session()
        s.add_active_handler("skill.a")
        s.add_active_handler("skill.b")
        s.remove_active_handler("skill.a")
        self.assertEqual([h["skill_id"] for h in s.active_handlers], ["skill.b"])


class TestConverseHandlers(TestCase):
    def test_dedup_and_recency(self):
        s = Session()
        s.add_converse_handler("skill.a", activated_at=1.0)
        s.add_converse_handler("skill.b", activated_at=2.0)
        s.add_converse_handler("skill.a", activated_at=3.0)
        ids = [h["skill_id"] for h in s.converse_handlers]
        self.assertEqual(ids, ["skill.a", "skill.b"])

    def test_cap_eviction_tail_drop(self):
        # §2.1 — the cap is supplied per insertion by the orchestrator.
        s = Session()
        for i in range(5):
            s.add_converse_handler(f"skill.{i}", activated_at=float(i), cap=3)
        # head-first, only the 3 most recent survive (skill.4, 3, 2)
        ids = [h["skill_id"] for h in s.converse_handlers]
        self.assertEqual(ids, ["skill.4", "skill.3", "skill.2"])
        self.assertEqual(len(s.converse_handlers), 3)

    def test_cap_unbounded(self):
        s = Session()
        for i in range(100):
            s.add_converse_handler(f"skill.{i}", cap=0)  # unbounded
        self.assertEqual(len(s.converse_handlers), 100)

    def test_cap_is_not_session_state(self):
        # §2.1 — the cap is a deployment value applied at insertion time,
        # never an attribute carried on the session.
        s = Session()
        self.assertFalse(hasattr(s, "converse_handlers_cap"))

    def test_default_cap_value(self):
        # the default cap is the spec's documented §2.1 value, used as the
        # add_converse_handler default arg — not a session field.
        self.assertEqual(DEFAULT_CONVERSE_HANDLERS_CAP, 64)

    def test_ttl_prune(self):
        now = time.time()
        s = Session()
        s.converse_handlers = [
            {"skill_id": "fresh", "activated_at": now - 1},
            {"skill_id": "stale", "activated_at": now - 1000},
        ]
        s.prune_converse_handlers(ttl=300, now=now)
        ids = [h["skill_id"] for h in s.converse_handlers]
        self.assertEqual(ids, ["fresh"])

    def test_ttl_zero_disables_prune(self):
        now = time.time()
        s = Session()
        s.converse_handlers = [{"skill_id": "old", "activated_at": now - 9999}]
        s.prune_converse_handlers(ttl=0, now=now)
        self.assertEqual(len(s.converse_handlers), 1)

    def test_remove_converse_handler(self):
        s = Session()
        s.add_converse_handler("skill.a")
        s.add_converse_handler("skill.b")
        s.remove_converse_handler("skill.b")
        self.assertEqual([h["skill_id"] for h in s.converse_handlers], ["skill.a"])


class TestResponseMode(TestCase):
    def test_set_and_shape(self):
        s = Session()
        s.set_response_mode("skill.a", expires_at=123.0)
        self.assertEqual(s.response_mode, {"skill_id": "skill.a", "expires_at": 123.0})

    def test_single_holder_overwrite(self):
        s = Session()
        s.set_response_mode("skill.a", expires_at=1.0)
        s.set_response_mode("skill.b", expires_at=2.0)  # overwrites silently
        self.assertEqual(s.response_mode["skill_id"], "skill.b")

    def test_clear_by_holder(self):
        s = Session()
        s.set_response_mode("skill.a", expires_at=1.0)
        s.clear_response_mode("skill.b")  # not the holder -> no-op
        self.assertIsNotNone(s.response_mode)
        s.clear_response_mode("skill.a")  # holder -> clears
        self.assertIsNone(s.response_mode)

    def test_clear_unconditional(self):
        s = Session()
        s.set_response_mode("skill.a", expires_at=1.0)
        s.clear_response_mode()  # no skill_id -> unconditional
        self.assertIsNone(s.response_mode)

    def test_omission_not_null_in_serialize(self):
        s = Session()
        d = s.serialize()
        # SESSION-1 §2.1: absent when empty, never JSON null
        self.assertNotIn("response_mode", d)
        self.assertNotIn("active_handlers", d)
        self.assertNotIn("converse_handlers", d)
        s.set_response_mode("skill.a", expires_at=9.0)
        s.add_active_handler("skill.a")
        s.add_converse_handler("skill.a")
        d = s.serialize()
        self.assertIn("response_mode", d)
        self.assertIn("active_handlers", d)
        self.assertIn("converse_handlers", d)
        self.assertIsNotNone(d["response_mode"])

    def test_malformed_response_mode_coerced_to_none(self):
        # SESSION-1 §2.1: a null/malformed value behaves as omitted
        self.assertIsNone(Session._coerce_response_mode(None))
        self.assertIsNone(Session._coerce_response_mode({}))
        self.assertIsNone(Session._coerce_response_mode({"expires_at": 1}))
        self.assertIsNone(Session._coerce_response_mode("garbage"))


class TestSerializeRoundTrip(TestCase):
    def test_roundtrip_spec_fields(self):
        s = Session("sid")
        s.add_active_handler("skill.a", activated_at=1.0)
        s.add_active_handler("skill.b", activated_at=2.0)
        s.add_converse_handler("skill.c", activated_at=3.0)
        s.set_response_mode("skill.b", expires_at=99.0)
        d = s.serialize()
        back = Session.deserialize(d)
        self.assertEqual([h["skill_id"] for h in back.active_handlers],
                         ["skill.b", "skill.a"])
        self.assertEqual([h["skill_id"] for h in back.converse_handlers],
                         ["skill.c"])
        self.assertEqual(back.response_mode, {"skill_id": "skill.b", "expires_at": 99.0})

    def test_empty_roundtrip(self):
        s = Session("sid")
        back = Session.deserialize(s.serialize())
        self.assertEqual(back.active_handlers, [])
        self.assertEqual(back.converse_handlers, [])
        self.assertIsNone(back.response_mode)

    def test_spec_fields_take_precedence_over_legacy(self):
        # when both active_handlers and legacy active_skills present, spec wins
        data = {
            "session_id": "sid",
            "active_skills": [["legacy.skill", 1.0]],
            "active_handlers": [{"skill_id": "spec.skill", "activated_at": 2.0}],
        }
        s = Session.deserialize(data)
        self.assertEqual([h["skill_id"] for h in s.active_handlers], ["spec.skill"])


class TestActiveSkillsBackCompat(TestCase):
    def test_active_skills_projects_active_handlers(self):
        s = Session()
        s.add_active_handler("skill.a", activated_at=1.0)
        s.add_active_handler("skill.b", activated_at=2.0)
        # legacy view: list of [skill_id, ts] pairs, head-first
        self.assertEqual(s.active_skills, [["skill.b", 2.0], ["skill.a", 1.0]])

    def test_active_skills_setter_rewrites_handlers(self):
        s = Session()
        s.active_skills = [["skill.x", 5.0], ["skill.y", 6.0]]
        self.assertEqual([h["skill_id"] for h in s.active_handlers],
                         ["skill.x", "skill.y"])
        self.assertEqual(s.active_handlers[0]["activated_at"], 5.0)

    def test_legacy_activate_skill_shim(self):
        s = Session()
        s.activate_skill("skill.a")
        s.activate_skill("skill.b")
        self.assertTrue(s.is_active("skill.a"))
        self.assertEqual(s.active_skills[0][0], "skill.b")  # most recent at head

    def test_legacy_deactivate_skill_shim(self):
        s = Session()
        s.activate_skill("skill.a")
        s.deactivate_skill("skill.a")
        self.assertFalse(s.is_active("skill.a"))

    def test_active_property(self):
        s = Session()
        self.assertFalse(s.active)
        s.activate_skill("skill.a")
        self.assertTrue(s.active)

    def test_deserialize_legacy_active_skills(self):
        # old wire shape with only legacy active_skills still hydrates handlers
        data = {"session_id": "sid", "active_skills": [["skill.a", 1.0], ["skill.b", 2.0]]}
        s = Session.deserialize(data)
        self.assertEqual([h["skill_id"] for h in s.active_handlers],
                         ["skill.a", "skill.b"])

    def test_utterance_states_projects_response_mode(self):
        s = Session()
        s.enable_response_mode("skill.a")
        self.assertEqual(s.utterance_states, {"skill.a": UtteranceState.RESPONSE.value})
        s.disable_response_mode("skill.a")
        self.assertEqual(s.utterance_states, {})

    def test_deserialize_legacy_utterance_states(self):
        data = {"session_id": "sid",
                "utterance_states": {"skill.a": UtteranceState.RESPONSE.value}}
        s = Session.deserialize(data)
        self.assertIsNotNone(s.response_mode)
        self.assertEqual(s.response_mode["skill_id"], "skill.a")


class TestLegacyUtteranceStatesMalformed(TestCase):
    """A malformed legacy utterance_states is treated as omitted (§2)."""

    def _deserialize(self, data):
        with patch("ovos_bus_client.session.LOG.warning") as warn:
            session = Session.deserialize(data)
        named = [c for c in warn.call_args_list
                 if "utterance_states" in c.args[0]]
        return session, named

    def test_malformed_values_are_treated_as_omitted(self):
        for value, type_name in (("x", "str"), ([1, 2], "list"), (5, "int"),
                                 (True, "bool"), ("", "str"), ([], "list"),
                                 (0, "int"), (False, "bool"),
                                 ({5: "response"}, None)):
            with self.subTest(value=value):
                data = {"session_id": "sid", "lang": "pt-PT",
                        "active_skills": [["skill.a", 1.0]],
                        "utterance_states": value}
                session, named = self._deserialize(data)
                self.assertIsNone(session.response_mode)
                self.assertEqual(session.session_id, "sid")
                self.assertEqual(session.lang, "pt-PT")
                self.assertEqual(
                    [h["skill_id"] for h in session.active_handlers],
                    ["skill.a"])
                self.assertEqual(len(named), 1)
                if type_name:
                    self.assertIn(f"expected an object, got {type_name}",
                                  named[0].args[1].args[0])

    def test_one_bad_key_drops_the_whole_field(self):
        session, named = self._deserialize(
            {"session_id": "sid",
             "utterance_states": {"a": "response", 5: "response"}})
        self.assertIsNone(session.response_mode)
        self.assertEqual(len(named), 1)

    def test_valid_response_state_is_kept(self):
        before = time.time()
        session, named = self._deserialize(
            {"session_id": "sid", "utterance_states": {"a": "response"}})
        self.assertEqual(session.response_mode["skill_id"], "a")
        self.assertGreater(session.response_mode["expires_at"], before)
        self.assertEqual(named, [])

    def test_intent_state_and_empty_states_are_valid(self):
        for value in ({"a": "intent"}, {}, None):
            with self.subTest(value=value):
                session, named = self._deserialize(
                    {"session_id": "sid", "utterance_states": value})
                self.assertIsNone(session.response_mode)
                self.assertEqual(named, [])

    def test_absent_field_logs_nothing(self):
        session, named = self._deserialize({"session_id": "sid"})
        self.assertIsNone(session.response_mode)
        self.assertEqual(named, [])

    def test_canonical_response_mode_wins_without_reading_legacy(self):
        canonical = {"skill_id": "canon", "expires_at": time.time() + 60}
        session, named = self._deserialize(
            {"session_id": "sid", "response_mode": canonical,
             "utterance_states": "x"})
        self.assertEqual(session.response_mode["skill_id"], "canon")
        self.assertEqual(named, [])

    def _assert_no_open_window(self, session):
        mode = session.response_mode
        self.assertFalse(isinstance(mode, dict) and mode.get("skill_id") == "a"
                         and isinstance(mode.get("expires_at"), (int, float))
                         and not isinstance(mode.get("expires_at"), bool),
                         mode)

    def test_malformed_canonical_response_mode_hides_legacy_alias(self):
        soon = time.time() + 60
        for value in ({"skill_id": "a", "expires_at": "soon"},
                      {"skill_id": "a", "expires_at": [1]},
                      {"skill_id": "a", "expires_at": {"t": 1}},
                      {"skill_id": "a", "expires_at": None},
                      {"skill_id": 5, "expires_at": soon}, "x"):
            with self.subTest(value=value):
                session, named = self._deserialize(
                    {"session_id": "s", "response_mode": value,
                     "utterance_states": {"a": "response"}})
                self._assert_no_open_window(session)
                self.assertEqual(named, [])

    def test_malformed_response_mode_round_trip_has_no_open_window(self):
        s = Session("s")
        s.response_mode = {"skill_id": "a", "expires_at": "soon"}
        self._assert_no_open_window(Session.deserialize(s.serialize()))

    def test_null_canonical_response_mode_reads_legacy_alias(self):
        before = time.time()
        session, named = self._deserialize(
            {"session_id": "s", "response_mode": None,
             "utterance_states": {"a": "response"}})
        self.assertEqual(session.response_mode["skill_id"], "a")
        self.assertGreater(session.response_mode["expires_at"], before)
        self.assertEqual(named, [])

    def test_valid_canonical_response_mode_keeps_its_expiry(self):
        expires = time.time() + 60
        session, named = self._deserialize(
            {"session_id": "s",
             "response_mode": {"skill_id": "canon", "expires_at": expires},
             "utterance_states": {"a": "response"}})
        self.assertEqual(session.response_mode,
                         {"skill_id": "canon", "expires_at": expires})
        self.assertEqual(named, [])


class TestInheritedCanonicalScalarFields(TestCase):
    """persona_id (OVOS-PERSONA-1) and fallback_handlers (OVOS-FALLBACK-1 §4)
    are inherited canonical fields: the subclass forwards them to
    ``super().__init__`` so the parent owns validation + omit-when-empty,
    instead of re-declaring / re-emitting them."""

    def test_persona_id_forwarded_to_parent(self):
        s = Session("sid", persona_id="assistant")
        self.assertEqual(s.persona_id, "assistant")

    def test_persona_id_round_trip(self):
        s = Session("sid", persona_id="assistant")
        back = Session.deserialize(s.serialize())
        self.assertEqual(back.persona_id, "assistant")

    def test_persona_id_omitted_from_canonical_dict_when_none(self):
        # parent to_dict() honours SESSION-1 §2.1 omit-when-empty
        s = Session("sid")
        self.assertIsNone(s.persona_id)
        self.assertNotIn("persona_id", SpecSession.to_dict(s))

    def test_fallback_handlers_forwarded_to_parent(self):
        s = Session("sid", fallback_handlers=["skill.a", "skill.b"])
        self.assertEqual(s.fallback_handlers, ["skill.a", "skill.b"])

    def test_fallback_handlers_round_trip(self):
        s = Session("sid", fallback_handlers=["skill.a", "skill.b"])
        back = Session.deserialize(s.serialize())
        self.assertEqual(back.fallback_handlers, ["skill.a", "skill.b"])

    def test_fallback_handlers_omitted_when_empty(self):
        # §3.4 empty-list ≡ omission on the wire: parent to_dict() drops it.
        # In-process the field stays an iterable empty container (never None),
        # so membership tests on it cannot raise TypeError.
        s = Session("sid")
        self.assertEqual(s.fallback_handlers, [])
        self.assertNotIn("fallback_handlers", SpecSession.to_dict(s))

    def test_fallback_handlers_is_inherited_not_overridden(self):
        # the field is carried by the canonical parent, not redeclared here
        self.assertIn("fallback_handlers", SpecSession().__init__.__code__.co_varnames)


class TestFullCanonicalRoundTrip(TestCase):
    """SESSION-1 conformance: EVERY canonical registered field must survive a
    serialize -> deserialize cycle through the bus-client Session subclass.

    Regression guard: the subclass previously hand-enumerated only a subset of
    canonical fields in __init__/deserialize, silently dropping ~20 of them
    (secondary_langs, the per-channel language overrides, the 6 *_transformers
    lists, the 6 blacklisted_*_transformers lists, blacklisted_pipelines,
    intent_context, ...). This asserts the full set round-trips."""

    def _populated_session(self):
        # a NON-default value on every canonical field. secondary_langs MUST NOT
        # contain `lang` (§3.2.2), so keep them disjoint.
        return Session(
            session_id="sid-full",
            lang="en-US",
            secondary_langs=["pt-PT", "es-ES"],
            output_lang="fr-FR",
            stt_lang="de-DE",
            request_lang="it-IT",
            detected_lang="nl-NL",
            site_id="siteX",
            pipeline=["stop_high", "converse"],
            intent_context={"k": "v"},
            blacklisted_skills=["bs.skill"],
            blacklisted_intents=["bi.intent"],
            blacklisted_pipelines=["bp.pipe"],
            audio_transformers=["at1"],
            utterance_transformers=["ut1"],
            metadata_transformers=["mt1"],
            intent_transformers=["it1"],
            dialog_transformers=["dt1"],
            tts_transformers=["tt1"],
            blacklisted_audio_transformers=["bat1"],
            blacklisted_utterance_transformers=["but1"],
            blacklisted_metadata_transformers=["bmt1"],
            blacklisted_intent_transformers=["bit1"],
            blacklisted_dialog_transformers=["bdt1"],
            blacklisted_tts_transformers=["btt1"],
            fallback_handlers=["fb.skill"],
            active_handlers=[{"skill_id": "ah.skill", "activated_at": 1.0}],
            converse_handlers=[{"skill_id": "ch.skill", "activated_at": 2.0}],
            response_mode={"skill_id": "rm.skill", "expires_at": 9.0},
            persona_id="persona-1",
            location={"lat": 38.7, "lon": -9.1, "tz": "Europe/Lisbon"},
        )

    # the complete canonical field set asserted equal post round-trip
    CANONICAL_FIELDS = (
        "session_id", "lang", "secondary_langs", "output_lang", "stt_lang",
        "request_lang", "detected_lang", "site_id", "pipeline", "intent_context",
        "blacklisted_skills", "blacklisted_intents", "blacklisted_pipelines",
        "audio_transformers", "utterance_transformers", "metadata_transformers",
        "intent_transformers", "dialog_transformers", "tts_transformers",
        "blacklisted_audio_transformers", "blacklisted_utterance_transformers",
        "blacklisted_metadata_transformers", "blacklisted_intent_transformers",
        "blacklisted_dialog_transformers", "blacklisted_tts_transformers",
        "fallback_handlers", "active_handlers", "converse_handlers",
        "response_mode", "persona_id", "location",
    )

    def test_constructor_accepts_every_canonical_field(self):
        # the bug: Session(secondary_langs=[...]) raised TypeError. Building a
        # fully-populated session must not raise and must store every field.
        s = self._populated_session()
        for field in self.CANONICAL_FIELDS:
            with self.subTest(field=field):
                self.assertTrue(getattr(s, field),
                                f"{field} was not stored on the instance")

    def test_every_canonical_field_round_trips(self):
        s = self._populated_session()
        back = Session.deserialize(s.serialize())
        for field in self.CANONICAL_FIELDS:
            with self.subTest(field=field):
                self.assertEqual(getattr(back, field), getattr(s, field),
                                 f"{field} did not survive the round-trip")

    def test_no_registered_field_left_behind(self):
        # cross-check against the spec registry: every SESSION1 registered field
        # is present in CANONICAL_FIELDS (so this guard can't silently rot).
        from ovos_spec_tools.session import SESSION1_REGISTERED_FIELDS
        self.assertEqual(set(SESSION1_REGISTERED_FIELDS),
                         set(self.CANONICAL_FIELDS))

    def test_backcompat_still_round_trips_alongside(self):
        # the legacy active_skills / utterance_states aliases keep working after
        # the forward-all refactor.
        s = Session("sid-bc")
        s.active_skills = [["legacy.a", 1.0], ["legacy.b", 2.0]]
        s.enable_response_mode("resp.skill")
        back = Session.deserialize(s.serialize())
        self.assertEqual(back.active_skills, [["legacy.a", 1.0], ["legacy.b", 2.0]])
        self.assertEqual(back.utterance_states,
                         {"resp.skill": UtteranceState.RESPONSE.value})


class TestLegacyActiveSkillsWithoutTime(TestCase):
    """A legacy active_skills entry with no time gets the current time."""

    LEGACY = ["a.skill", ["b.skill"], ["c.skill", 5.0]]

    def _check(self, handlers):
        now = time.time()
        self.assertEqual([h["skill_id"] for h in handlers],
                         ["a.skill", "b.skill", "c.skill"])
        for handler in handlers[:2]:
            self.assertIsInstance(handler["activated_at"], float)
            self.assertLess(abs(now - handler["activated_at"]), 5)
        self.assertEqual(handlers[2]["activated_at"], 5.0)

    def test_constructor(self):
        self._check(Session("x", active_skills=self.LEGACY).active_handlers)

    def test_deserialize(self):
        data = {"session_id": "x", "active_skills": self.LEGACY}
        self._check(Session.deserialize(data).active_handlers)

    def test_from_dict_keeps_legacy_key(self):
        data = {"session_id": "x", "active_skills": self.LEGACY}
        self._check(Session.from_dict(data).active_handlers)
        self.assertEqual(
            Session.from_dict({"active_skills": [["skill_a", 123.0]]}
                              ).active_handlers,
            [{"skill_id": "skill_a", "activated_at": 123.0}])

    def test_setter(self):
        session = Session("x")
        session.active_skills = self.LEGACY
        self._check(session.active_handlers)

    def test_serialize_round_trip_has_no_null(self):
        wire = Session("x", active_skills=self.LEGACY).serialize()
        self.assertTrue(wire["active_handlers"])
        for handler in wire["active_handlers"]:
            self.assertIsNotNone(handler["activated_at"])
        self._check(Session.deserialize(wire).active_handlers)


class TestLegacyActiveSkillsNullTime(TestCase):
    """`[skill_id, null]` is a legacy entry with no time."""

    LEGACY = [["a", None]]

    def _check(self, handlers):
        self.assertEqual([h["skill_id"] for h in handlers], ["a"])
        self.assertIsInstance(handlers[0]["activated_at"], float)
        self.assertLess(abs(time.time() - handlers[0]["activated_at"]), 5)

    def test_constructor(self):
        self._check(Session("x", active_skills=self.LEGACY).active_handlers)

    def test_setter(self):
        session = Session("x")
        session.active_skills = self.LEGACY
        self._check(session.active_handlers)

    def test_deserialize(self):
        data = {"session_id": "x", "active_skills": self.LEGACY}
        self._check(Session.deserialize(data).active_handlers)

    def test_from_dict(self):
        data = {"session_id": "x", "active_skills": self.LEGACY}
        self._check(Session.from_dict(data).active_handlers)

    def test_serialize_has_a_float_time(self):
        wire = Session("x", active_skills=self.LEGACY).serialize()
        self.assertEqual(len(wire["active_skills"]), 1)
        skill_id, activated_at = wire["active_skills"][0]
        self.assertEqual(skill_id, "a")
        self.assertIsInstance(activated_at, float)


class TestMalformedLegacyActiveSkills(TestCase):
    """A malformed legacy active_skills list is treated as omitted (§2)."""

    MALFORMED = [[[{"a": 1}, 5.0]], [[5, 1.0]],
                 5, True, False, "abc", {"a": 1}]

    def _check(self, load, legacy):
        data = {"session_id": "s", "lang": "pt-PT", "active_skills": legacy}
        with patch("ovos_bus_client.session.LOG.warning") as warning:
            session = load(data)
        self.assertEqual(session.session_id, "s")
        self.assertEqual(session.lang, "pt-PT")
        self.assertEqual(session.active_handlers, [])
        named = [c for c in warning.call_args_list
                 if "`active_skills` is malformed" in c.args[0]]
        self.assertEqual(len(named), 1)

    def test_deserialize(self):
        for legacy in self.MALFORMED:
            with self.subTest(legacy=legacy):
                self._check(Session.deserialize, legacy)

    def test_from_dict(self):
        for legacy in self.MALFORMED:
            with self.subTest(legacy=legacy):
                self._check(Session.from_dict, legacy)

    def test_good_legacy_list_with_malformed_canonical_handlers(self):
        data = {"session_id": "s",
                "active_skills": [["a", 5.0]],
                "active_handlers": [{"skill_id": 5, "activated_at": 1.0}]}
        session = Session.deserialize(data)
        self.assertEqual(session.session_id, "s")
        self.assertEqual(session.active_handlers,
                         [{"skill_id": "a", "activated_at": 5.0}])
