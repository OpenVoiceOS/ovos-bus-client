"""on_collect() keeps one collector per (topic, handler).

A handler passed to on_collect() for several topics has one collector on each
topic. remove(topic, handler) removes the collector of that topic only. Once
every topic is removed, the listeners and the three registries are back to
their size before the sequence.
"""
import threading
import unittest
from unittest.mock import MagicMock

from ovos_bus_client.client.client import MessageBusClient
from ovos_bus_client.message import Message

PLAIN_A = "plain.a"
PLAIN_B = "plain.b"
MIG = "recognizer_loop:utterance"
OTHER = "other.topic"
TOPICS = (PLAIN_A, PLAIN_B, MIG, OTHER)


def handler(message):
    pass


class TestOnCollectPerTopic(unittest.TestCase):
    def setUp(self):
        self.bus = MessageBusClient()
        self.before = self._sizes()

    def _sizes(self):
        bus = self.bus
        return (len(bus.wrapped_funcs), len(bus._dedup_registrations),
                len(bus._handler_guards))

    def _assert_clean(self):
        for topic in TOPICS:
            self.assertEqual(len(self.bus.emitter.listeners(topic)), 0, topic)
        self.assertEqual(self._sizes(), self.before)

    def test_s1_plain_topic_removed(self):
        bus = self.bus
        bus.on_collect(PLAIN_A, handler)
        bus.remove(PLAIN_A, handler)
        self._assert_clean()

    def test_s2_two_plain_topics_removed_in_order(self):
        bus = self.bus
        bus.on_collect(PLAIN_A, handler)
        bus.on_collect(PLAIN_B, handler)
        bus.remove(PLAIN_A, handler)
        bus.remove(PLAIN_B, handler)
        self._assert_clean()

    def test_s3_two_plain_topics_removed_in_reverse_order(self):
        bus = self.bus
        bus.on_collect(PLAIN_A, handler)
        bus.on_collect(PLAIN_B, handler)
        bus.remove(PLAIN_B, handler)
        bus.remove(PLAIN_A, handler)
        self._assert_clean()

    def test_s4_migrated_collector_then_plain_collector(self):
        bus = self.bus
        bus.on_collect(MIG, handler)
        bus.on_collect(PLAIN_A, handler)
        bus.remove(PLAIN_A, handler)
        bus.remove(MIG, handler)
        self._assert_clean()

    def test_s5_plain_collector_then_migrated_collector(self):
        bus = self.bus
        bus.on_collect(PLAIN_A, handler)
        bus.on_collect(MIG, handler)
        bus.remove(PLAIN_A, handler)
        bus.remove(MIG, handler)
        self._assert_clean()

    def test_s6_migrated_on_then_plain_collector_remove_migrated_first(self):
        bus = self.bus
        bus.on(MIG, handler)
        bus.on_collect(PLAIN_A, handler)
        bus.remove(MIG, handler)
        bus.remove(PLAIN_A, handler)
        self._assert_clean()

    def test_s7_migrated_on_then_plain_collector_remove_plain_first(self):
        bus = self.bus
        bus.on(MIG, handler)
        bus.on_collect(PLAIN_A, handler)
        bus.remove(PLAIN_A, handler)
        bus.remove(MIG, handler)
        self._assert_clean()

    def test_s8_remove_from_unrelated_topic_keeps_collector(self):
        bus = self.bus
        bus.on_collect(PLAIN_A, handler)
        bus.remove(OTHER, handler)
        self.assertEqual(len(bus.emitter.listeners(PLAIN_A)), 1)
        bus.remove(PLAIN_A, handler)
        self._assert_clean()

    def test_s9_migrated_collector_survives_unrelated_removal(self):
        bus = self.bus
        bus.on_collect(MIG, handler)
        bus.remove(OTHER, handler)
        self.assertEqual(len(bus.emitter.listeners(MIG)), 1)
        bus.remove(MIG, handler)
        self._assert_clean()

    def test_s11_on_then_collector_on_same_topic(self):
        bus = self.bus
        bus.on(PLAIN_A, handler)
        bus.on_collect(PLAIN_A, handler)
        bus.remove(PLAIN_A, handler)
        bus.remove(PLAIN_A, handler)
        self._assert_clean()

    def test_s12_remove_all_listeners_then_collect_again(self):
        bus = self.bus
        bus.on_collect(PLAIN_A, handler)
        bus.remove_all_listeners(PLAIN_A)
        bus.on_collect(PLAIN_A, handler)
        bus.remove(PLAIN_A, handler)
        self._assert_clean()

    def test_remove_all_listeners_drops_the_collector_slot(self):
        bus = self.bus
        bus.on_collect(PLAIN_A, handler)
        bus.on_collect(PLAIN_B, handler)
        bus.remove_all_listeners(PLAIN_A)
        self.assertNotIn((PLAIN_A, handler), bus.wrapped_funcs)
        self.assertIn((PLAIN_B, handler), bus.wrapped_funcs)
        bus.remove(PLAIN_B, handler)
        self._assert_clean()

    def test_message_on_one_topic_reaches_handler_through_its_collector(self):
        bus = self.bus
        bus.emit = MagicMock()
        seen = []
        done = threading.Event()

        def collect(msg):
            seen.append(msg.msg_type)
            done.set()

        bus.on_collect(PLAIN_A, collect)
        bus.on_collect(PLAIN_B, collect)
        bus.emitter.emit(PLAIN_A, Message(PLAIN_A, context={"__collect_id__": "q1"}))
        self.assertTrue(done.wait(5))
        self.assertEqual(seen, [PLAIN_A])
        self.assertEqual(len(bus.emitter.listeners(PLAIN_B)), 1)

    def test_remove_all_listeners_survives_a_collector_added_meanwhile(self):
        bus = self.bus

        class Topic(str):
            """Its comparison adds a collector, as a second thread can."""
            __hash__ = str.__hash__

            def __eq__(self, other):
                if ("late.topic", handler) not in bus.wrapped_funcs:
                    bus.on_collect("late.topic", handler)
                return str.__eq__(self, other)

        bus.on_collect(Topic(PLAIN_A), handler)
        bus.remove_all_listeners(OTHER)
        self.assertIn((PLAIN_A, handler), bus.wrapped_funcs)
        self.assertIn(("late.topic", handler), bus.wrapped_funcs)

    def test_remove_survives_a_slot_removed_meanwhile(self):
        bus = self.bus

        class Vanishing(dict):
            """Its membership test drops the slot, as a second thread can."""

            def __contains__(self, key):
                found = super().__contains__(key)
                self.pop(key, None)
                return found

        bus.wrapped_funcs = Vanishing()
        bus.on_collect(PLAIN_A, handler)
        bus.remove(PLAIN_A, handler)
        self.assertEqual(dict(bus.wrapped_funcs), {})

    def test_remove_survives_a_registration_removed_meanwhile(self):
        bus = self.bus
        bus.on(MIG, handler)
        remove_normal = bus._remove_normal

        def and_a_second_remover(event_name, wrapped):
            remove_normal(event_name, wrapped)
            bus.remove_all_listeners(event_name)  # as a second thread can

        bus._remove_normal = and_a_second_remover
        bus.remove(MIG, handler)
        self._assert_clean()

    def test_s10_repeat_on_collect_replaces_the_collector(self):
        for topic in (PLAIN_A, MIG, "skill.x:intent.y"):
            with self.subTest(topic=topic):
                bus = self.bus
                bus.on_collect(topic, handler)
                bus.on_collect(topic, handler)
                self.assertEqual(len(bus.emitter.listeners(topic)), 1)
                bus.remove(topic, handler)
                self.assertEqual(bus.emitter.listeners(topic), [])
                self.assertEqual(self._sizes(), self.before)
                self.assertEqual(bus._intent_pair_guards, {})

    def test_repeat_on_collect_runs_the_handler_once_with_the_last_timeout(self):
        bus = self.bus
        acks = []
        bus.emit = acks.append
        calls = threading.Semaphore(0)

        def collect(msg):
            calls.release()

        bus.on_collect(PLAIN_A, collect, timeout=1)
        bus.on_collect(PLAIN_A, collect, timeout=7)
        bus.emitter.emit(PLAIN_A, Message(PLAIN_A, context={"__collect_id__": "q1"}))
        self.assertTrue(calls.acquire(timeout=5))
        self.assertFalse(calls.acquire(timeout=0.5))
        self.assertEqual([(m.msg_type, m.data["timeout"]) for m in acks],
                         [(PLAIN_A + ".handling", 7)])


if __name__ == "__main__":
    unittest.main()
