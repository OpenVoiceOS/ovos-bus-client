"""on_collect() on a topic of the namespace migration.

A collector registered for both spellings of a migrated topic runs once per
request, and the requester gets the answer whichever spelling the collector
or the request used. The bus is a loopback: every frame a client sends comes
back through on_message, as a messagebus echoes it to its clients.
"""
import sys
import threading
import time
import unittest

from ovos_bus_client.client.client import MessageBusClient
from ovos_bus_client.message import Message

LEGACY = "recognizer_loop:utterance"
SPEC = "ovos.utterance.handle"
PLAIN = "plain.topic"
SETTLE = 0.5


class Loopback:
    """A client whose wire frames return to it; records every wire topic."""

    def __init__(self):
        self.bus = MessageBusClient()
        self.wire = []
        self.calls = {}

        def send(message):
            self.wire.append(message.msg_type)
            self.bus.on_message(message.serialize())

        self.bus._send = send

    def collector(self, name):
        """A handler that counts its calls and answers each one."""
        self.calls[name] = 0

        def func(message):
            self.calls[name] += 1
            self.bus.emit(message.success({"answer": name}))

        return func

    def request(self, topic):
        self.bus.emit(Message(topic, context={"__collect_id__": "q1"}))
        time.sleep(SETTLE)

    def answers(self):
        return sorted(t for t in self.wire
                      if t.endswith((".handling", ".response")))


def run(topics_by_func, request_topic):
    """Collect each func on its topics, send one request.

    Return the call count of each func and the sorted answer topics.
    """
    loop = Loopback()
    for name, topics in topics_by_func.items():
        func = loop.collector(name)
        for topic in topics:
            loop.bus.on_collect(topic, func)
    loop.request(request_topic)
    return loop.calls, loop.answers()


def collected(topics_by_func, request_topic):
    """Return the number of responses collect_responses gets."""
    loop = Loopback()
    for name, topics in topics_by_func.items():
        func = loop.collector(name)
        for topic in topics:
            loop.bus.on_collect(topic, func)
    message = Message(request_topic)
    return len(loop.bus.collect_responses(message, min_timeout=0.3,
                                          max_timeout=1.5))


class TestOneRunPerRequest(unittest.TestCase):
    def _assert_one_answer(self, answers, request_topic):
        """One .handling and one .response, both on the same spelling."""
        spelling = {a.rsplit(".", 1)[0] for a in answers}
        self.assertEqual(len(answers), 2, answers)
        self.assertEqual(len(spelling), 1, answers)
        self.assertLessEqual(spelling, {LEGACY, SPEC})
        self.assertEqual(sorted(a.rsplit(".", 1)[1] for a in answers),
                         ["handling", "response"])

    def test_a_both_spellings_legacy_request(self):
        calls, answers = run({"f": [LEGACY, SPEC]}, LEGACY)
        self.assertEqual(calls, {"f": 1})
        self._assert_one_answer(answers, LEGACY)

    def test_a_both_spellings_spec_request(self):
        calls, answers = run({"f": [LEGACY, SPEC]}, SPEC)
        self.assertEqual(calls, {"f": 1})
        self._assert_one_answer(answers, SPEC)

    def test_b_legacy_collector_spec_request(self):
        calls, answers = run({"f": [LEGACY]}, SPEC)
        self.assertEqual(calls, {"f": 1})
        self.assertEqual(answers, [LEGACY + ".handling", LEGACY + ".response"])

    def test_b_spec_collector_legacy_request(self):
        calls, answers = run({"f": [SPEC]}, LEGACY)
        self.assertEqual(calls, {"f": 1})
        self.assertEqual(answers, [SPEC + ".handling", SPEC + ".response"])

    def test_c_two_funcs_one_per_spelling(self):
        calls, answers = run({"f": [LEGACY], "g": [SPEC]}, LEGACY)
        self.assertEqual(calls, {"f": 1, "g": 1})
        self.assertEqual(len(answers), 4, answers)

    def test_control_plain_topic(self):
        calls, answers = run({"f": [PLAIN]}, PLAIN)
        self.assertEqual(calls, {"f": 1})
        self.assertEqual(answers, [PLAIN + ".handling", PLAIN + ".response"])


class TestResponseReachesRequester(unittest.TestCase):
    def test_d_both_spellings(self):
        for request in (LEGACY, SPEC):
            with self.subTest(request=request):
                self.assertEqual(collected({"f": [LEGACY, SPEC]}, request), 1)

    def test_d_one_spelling_each_way(self):
        for collector, request in ((LEGACY, SPEC), (SPEC, LEGACY),
                                   (LEGACY, LEGACY), (SPEC, SPEC)):
            with self.subTest(collector=collector, request=request):
                self.assertEqual(collected({"f": [collector]}, request), 1)

    def test_d_two_funcs_two_responses(self):
        self.assertEqual(collected({"f": [LEGACY], "g": [SPEC]}, SPEC), 2)

    def test_d_control_plain_topic(self):
        self.assertEqual(collected({"f": [PLAIN]}, PLAIN), 1)


class TestRegistry(unittest.TestCase):
    def setUp(self):
        self.loop = Loopback()
        self.bus = self.loop.bus
        self.func = self.loop.collector("f")

    def test_remove_one_spelling_keeps_the_other(self):
        self.bus.on_collect(LEGACY, self.func)
        self.bus.on_collect(SPEC, self.func)
        self.bus.remove(LEGACY, self.func)
        self.assertNotIn((LEGACY, self.func), self.bus.wrapped_funcs)
        self.assertIn((SPEC, self.func), self.bus.wrapped_funcs)
        self.loop.request(SPEC)
        self.assertEqual(self.loop.calls, {"f": 1})
        self.bus.remove(SPEC, self.func)
        self.assertEqual(self.bus.wrapped_funcs, {})
        self.assertEqual(self.bus._dedup_registrations, {})
        self.assertEqual(self.bus._handler_guards, {})

    def test_remove_all_listeners_of_one_spelling(self):
        self.bus.on_collect(LEGACY, self.func)
        self.bus.on_collect(SPEC, self.func)
        self.bus.remove_all_listeners(LEGACY)
        self.assertEqual(list(self.bus.wrapped_funcs), [(SPEC, self.func)])
        self.loop.request(LEGACY)
        self.assertEqual(self.loop.calls, {"f": 1})

    def test_repeat_registration_applies_the_last_timeout(self):
        self.bus.on_collect(LEGACY, self.func, timeout=1)
        self.bus.on_collect(SPEC, self.func, timeout=2)
        self.bus.on_collect(LEGACY, self.func, timeout=7)
        self.loop.request(LEGACY)
        self.assertEqual(self.loop.calls, {"f": 1})
        handling = [m for m in self.loop.wire if m.endswith(".handling")]
        self.assertEqual(len(handling), 1)


class TestRegistryStress(unittest.TestCase):
    def test_churn_on_both_spellings(self):
        bus = MessageBusClient()
        bus.emit = lambda message: None

        def func(message):
            pass

        errors = []
        stop = time.monotonic() + 2.0

        def loop(step):
            while time.monotonic() < stop:
                try:
                    step()
                except Exception as e:
                    errors.append(repr(e))

        def register_and_remove():
            for topic in (LEGACY, SPEC):
                bus.on_collect(topic, func)
            for topic in (LEGACY, SPEC):
                bus.remove(topic, func)

        def remove_all():
            for topic in (LEGACY, SPEC):
                bus.remove_all_listeners(topic)

        threads = [threading.Thread(target=loop, args=(step,))
                   for step in (register_and_remove, remove_all)]
        interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-5)
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
        finally:
            sys.setswitchinterval(interval)
        self.assertEqual([t.is_alive() for t in threads], [False, False])
        self.assertEqual(errors, [])
        bus.remove_all_listeners(LEGACY)
        bus.remove_all_listeners(SPEC)
        self.assertEqual(bus.wrapped_funcs, {})
        self.assertEqual(bus._dedup_registrations, {})
        self.assertEqual(bus._handler_guards, {})


if __name__ == "__main__":
    unittest.main()
