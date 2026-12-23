"""Coverage tests for ovos_bus_client.apis.ocp.OCPQuery."""
import time
import unittest
from unittest import TestCase
from unittest.mock import MagicMock, patch

import pytest
from ovos_utils.fakebus import FakeBus
from ovos_utils.ocp import MediaType

from ovos_bus_client.apis.ocp import OCPQuery
from ovos_bus_client.message import Message


def _make_query():
    from ovos_bus_client.apis.ocp import OCPQuery
    from ovos_utils.ocp import MediaType
    bus = MagicMock()
    # is_gui_running / is_gui_connected called inside reset(); patch to False
    with patch("ovos_bus_client.apis.ocp.is_gui_running", return_value=False), \
         patch("ovos_bus_client.apis.ocp.is_gui_connected", return_value=False):
        q = OCPQuery("play music", bus, media_type=MediaType.GENERIC)
    return q, bus


class TestOCPQueryConstruction(TestCase):
    def test_construct(self):
        q, _ = _make_query()
        self.assertEqual(q.query, "play music")
        self.assertEqual(q.active_skills, {})
        self.assertFalse(q.searching)
        self.assertEqual(q.query_replies, [])


class TestOCPQueryWithoutGui(TestCase):
    """No GUI service answers on this bus."""

    def setUp(self):
        self.bus = FakeBus()
        self.sent = []
        self.bus.on("message", lambda m: self.sent.append(Message.deserialize(m).msg_type))

    def test_a_query_does_not_wait_for_a_gui(self):
        begin = time.monotonic()
        q = OCPQuery("play jazz", self.bus, media_type=MediaType.MUSIC)
        self.assertLess(time.monotonic() - begin, 1)
        self.assertEqual(self.sent, [])
        q.send(source_message=Message("recognizer_loop:utterance"))
        self.assertEqual(self.sent, ["ovos.common_play.query"])


class TestOCPQuerySend(TestCase):
    def test_send_no_skill_id(self):
        q, bus = _make_query()
        src = Message("recognizer_loop:utterance", context={})
        q.send(source_message=src)
        # query message emitted
        emitted_types = [c.args[0].msg_type for c in bus.emit.call_args_list]
        self.assertIn("ovos.common_play.query", emitted_types)
        self.assertTrue(q.searching)

    def test_send_with_skill_id(self):
        q, bus = _make_query()
        src = Message("recognizer_loop:utterance", context={})
        q.send(skill_id="my.music.skill", source_message=src)
        emitted = bus.emit.call_args[0][0]
        self.assertEqual(emitted.msg_type, "ovos.common_play.query.my.music.skill")


class TestOCPQueryHandlers(TestCase):
    def setUp(self):
        self.q, self.bus = _make_query()

    def test_handle_search_start_registers_skill(self):
        msg = Message("ovos.common_play.skill.search_start",
                      {"skill_id": "music.skill"})
        self.q.handle_skill_search_start(msg)
        self.assertIn("music.skill", self.q.active_skills)

    def test_handle_response_for_wrong_phrase_ignored(self):
        self.q.searching = True
        msg = Message("ovos.common_play.query.response", {
            "phrase": "different query",
            "skill_id": "x", "results": [{}],
        })
        self.q.handle_skill_response(msg)
        self.assertEqual(self.q.query_replies, [])

    def test_handle_response_collects_results(self):
        self.q.searching = True
        msg = Message("ovos.common_play.query.response", {
            "phrase": "play music",
            "skill_id": "music.skill",
            "results": [{"uri": "x", "match_confidence": 50}],
        })
        self.q.handle_skill_response(msg)
        self.assertEqual(len(self.q.query_replies), 1)

    def test_handle_response_extends_timeout_when_searching_flag(self):
        self.q.searching = True
        baseline = self.q.query_timeouts
        msg = Message("ovos.common_play.query.response", {
            "phrase": "play music",
            "skill_id": "music.skill",
            "searching": True,
            "timeout": 2,
        })
        self.q.handle_skill_response(msg)
        self.assertGreater(self.q.query_timeouts, baseline)

    def test_handle_response_high_confidence_stops_search(self):
        self.q.searching = True
        self.q.search_start = time.time()
        msg = Message("ovos.common_play.query.response", {
            "phrase": "play music",
            "skill_id": "music.skill",
            "results": [{"uri": "x", "match_confidence": 99}],
        })
        # disable grace period so we don't block the test
        self.q.config = {"early_stop_grace_period": 0}
        self.q.handle_skill_response(msg)
        self.assertFalse(self.q.searching)

    def test_handle_search_end_removes_skill(self):
        self.q.searching = True
        self.q.handle_skill_search_start(Message("s", {"skill_id": "music.skill"}))
        self.q.handle_skill_response(Message("r", {
            "phrase": "play music", "skill_id": "music.skill", "searching": False}))
        self.assertIn("music.skill", self.q.active_skills)
        self.q.handle_skill_search_end(Message("e", {"skill_id": "music.skill"}))
        self.assertNotIn("music.skill", self.q.active_skills)

    def test_results_filters_empty(self):
        self.q.query_replies = [
            {"results": [1]},
            {"results": []},
            {"other": "x"},
        ]
        self.assertEqual(self.q.results, [{"results": [1]}])


class TestOCPQueryEventLifecycle(TestCase):
    def test_register_and_remove_events(self):
        q, bus = _make_query()
        q.register_events()
        self.assertEqual(bus.on.call_count, 3)
        q.remove_events()
        self.assertEqual([c.args for c in bus.remove.call_args_list],
                         [c.args for c in bus.on.call_args_list])
        bus.remove_all_listeners.assert_not_called()


class TestOCPQueryWait(TestCase):
    def test_wait_returns_when_searching_false(self):
        q, _ = _make_query()
        q.searching = False
        q.search_start = time.time()
        q.wait()  # should return immediately

    def test_wait_times_out(self):
        q, _ = _make_query()
        q.searching = True
        q.search_start = time.time() - 100  # way past
        q.wait()
        self.assertFalse(q.searching)


class TestParallelQueries(TestCase):
    """Two queries on one bus. The messages have the keys that
    OVOSCommonPlaybackSkill sends: a start and an end name no phrase."""

    def setUp(self):
        self.bus = FakeBus()
        self.a = self._query("play jazz")
        self.b = self._query("play rock")

    def _query(self, phrase):
        with patch("ovos_bus_client.apis.ocp.is_gui_running", return_value=False), \
             patch("ovos_bus_client.apis.ocp.is_gui_connected", return_value=False):
            return OCPQuery(phrase, self.bus, media_type=MediaType.MUSIC,
                            config={"max_timeout": 10})

    def _send(self, query, skill_id=None):
        query.send(skill_id=skill_id, source_message=Message("recognizer_loop:utterance"))

    def _start(self, skill_id="s"):
        self.bus.emit(Message("ovos.common_play.skill.search_start", {"skill_id": skill_id}))

    def _end(self, skill_id="s"):
        self.bus.emit(Message("ovos.common_play.skill.search_end", {"skill_id": skill_id}))

    def _answer(self, phrase, uri=None, skill_id="s"):
        data = {"phrase": phrase, "skill_id": skill_id, "searching": False}
        if uri:
            data["results"] = [{"uri": uri, "match_confidence": 50}]
        self.bus.emit(Message("ovos.common_play.query.response", data))

    def _uris(self, query):
        return [r["uri"] for reply in query.results for r in reply["results"]]

    def test_each_query_gets_its_results_before_its_timeout(self):
        begin = time.time()
        self._send(self.a)
        self._send(self.b)
        self._start()
        self._answer("play jazz", "jazz.mp3")
        self._end()
        self.assertFalse(self.a.searching)
        self.assertTrue(self.b.searching, "the end of A ended B")
        self.a.wait()  # removes the handlers of A only

        self._start()
        self._answer("play rock", "rock.mp3")
        self._end()
        self.b.wait()
        self.assertEqual(self._uris(self.a), ["jazz.mp3"])
        self.assertEqual(self._uris(self.b), ["rock.mp3"])
        self.assertLess(time.time() - begin, 5)

    def test_a_skill_that_searches_for_both_ends_each_query_after_its_results(self):
        self._send(self.a)
        self._send(self.b)
        self._start()
        self._start()
        self._answer("play rock", "rock1.mp3")
        self._answer("play jazz", "jazz.mp3")
        self._end()
        self.assertTrue(self.b.searching)
        self._answer("play rock", "rock2.mp3")
        self._end()
        self.assertFalse(self.a.searching)
        self.assertFalse(self.b.searching)
        self.assertEqual(self._uris(self.b), ["rock1.mp3", "rock2.mp3"])

    def test_a_query_to_one_skill_does_not_wait_for_the_others(self):
        self._send(self.a)
        self._send(self.b, skill_id="s")
        self._start("other")
        self._start()
        self._answer("play rock", "rock.mp3")
        self._end()
        self.assertFalse(self.b.searching)

    def test_the_end_can_come_before_the_answer(self):
        self._send(self.a)
        self._start()
        self._end()
        self._answer("play jazz")
        self.assertFalse(self.a.searching)

    @pytest.mark.xfail(strict=True, raises=AssertionError,
                       reason="https://github.com/OpenVoiceOS/ovos-bus-client/issues/495")
    def test_an_earlier_search_of_a_skill_does_not_end_a_later_query(self):
        self._start()  # for the query of someone else, before A
        self._send(self.a)
        self._start()
        self._answer("play jazz", "jazz1.mp3")
        self._end()  # the end of the earlier search
        self.assertTrue(self.a.searching, "the end of the earlier search ended A")

    def test_the_end_of_a_search_does_not_end_the_next_one(self):
        """An answer and an end in two threads both finish the search. The
        second one can wake after the query is sent again."""
        def send_again(seconds):
            self.a.searching = False
            self.a.remove_events()
            self._send(self.a)

        self._send(self.a)
        self._start()
        self._answer("play jazz")
        with patch("ovos_bus_client.apis.ocp.time.sleep", side_effect=send_again):
            self._end()
        self.assertTrue(self.a.searching, "the first search ended the second one")

    def test_a_query_leaves_the_listeners_of_others(self):
        topics = ("ovos.common_play.skill.search_start",
                  "ovos.common_play.skill.search_end",
                  "ovos.common_play.query.response")
        seen = []
        for topic in topics:
            self.bus.on(topic, lambda m: seen.append(m.msg_type))
        self._send(self.a)
        self.a.searching = False
        self.a.wait()
        self._start()
        self._answer("play jazz")
        self._end()
        self.assertEqual(sorted(seen), sorted(topics))


if __name__ == "__main__":
    unittest.main()
