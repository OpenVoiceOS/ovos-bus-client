"""remove(plain_topic, func) when func is also registered on a migrated topic.

A handler on a migrated topic is a key of ``_dedup_registrations``. Removing it
from a topic with no dedup registration must still remove the plain listener
and must leave the migrated registration, its entry and its guard alone.
"""
import unittest

from ovos_bus_client.client.client import MessageBusClient
from ovos_bus_client.message import Message

MIGRATED = "recognizer_loop:utterance"
PLAIN = "plain.topic"
PLAIN2 = "other.plain.topic"


def handler(message):
    pass


def count(bus, topic):
    return len(bus.emitter.listeners(topic))


class TestRemovePlainTopic(unittest.TestCase):
    def setUp(self):
        self.bus = MessageBusClient()

    def _assert_migrated_intact(self, func=handler):
        bus = self.bus
        self.assertEqual(count(bus, MIGRATED), 1)
        self.assertEqual([ev for ev, _ in bus._dedup_registrations[func]],
                         [MIGRATED])
        self.assertIn(func, bus._handler_guards)

    def _assert_fully_released(self, func=handler):
        bus = self.bus
        self.assertEqual(count(bus, MIGRATED), 0)
        self.assertEqual(count(bus, PLAIN), 0)
        self.assertNotIn(func, bus._dedup_registrations)
        self.assertNotIn(func, bus._handler_guards)

    def test_migrated_first(self):
        bus = self.bus
        bus.on(MIGRATED, handler)
        bus.on(PLAIN, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self._assert_migrated_intact()
        bus.remove(MIGRATED, handler)
        self._assert_fully_released()

    def test_plain_first(self):
        bus = self.bus
        bus.on(PLAIN, handler)
        bus.on(MIGRATED, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self._assert_migrated_intact()
        bus.remove(MIGRATED, handler)
        self._assert_fully_released()

    def test_two_plain_topics_removed_independently(self):
        bus = self.bus
        bus.on(MIGRATED, handler)
        bus.on(PLAIN, handler)
        bus.on(PLAIN2, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self.assertEqual(count(bus, PLAIN2), 1)
        bus.remove(PLAIN2, handler)
        self.assertEqual(count(bus, PLAIN2), 0)
        self._assert_migrated_intact()

    def test_once_on_plain_topic(self):
        bus = self.bus
        bus.on(MIGRATED, handler)
        bus.once(PLAIN, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self._assert_migrated_intact()

    def test_once_on_migrated_topic(self):
        bus = self.bus
        bus.once(MIGRATED, handler)
        bus.on(PLAIN, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self._assert_migrated_intact()
        bus.remove(MIGRATED, handler)
        self._assert_fully_released()

    def test_on_collect_on_plain_topic_with_migrated_registration(self):
        bus = self.bus
        bus.on(MIGRATED, handler)
        bus.on_collect(PLAIN, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self.assertNotIn((PLAIN, handler), bus.wrapped_funcs)
        self._assert_migrated_intact()

    def test_on_collect_on_migrated_topic_still_removed(self):
        bus = self.bus
        bus.on_collect(MIGRATED, handler)
        self.assertEqual(count(bus, MIGRATED), 1)
        bus.remove(MIGRATED, handler)
        self.assertEqual(count(bus, MIGRATED), 0)
        self.assertEqual(bus._dedup_registrations, {})
        self.assertEqual(bus._handler_guards, {})
        self.assertNotIn((MIGRATED, handler), bus.wrapped_funcs)

    def test_intent_pair_guard_survives_plain_removal(self):
        bus = self.bus
        intent = "sk.x:Greet"
        bus.on(intent, handler)
        bus.on(PLAIN, handler)
        guards = dict(bus._intent_pair_guards)
        self.assertEqual(len(guards), 1)
        bus.remove(PLAIN, handler)
        self.assertEqual(bus._intent_pair_guards, guards)
        self.assertEqual(count(bus, intent), 1)
        bus.remove(intent, handler)
        self.assertEqual(bus._intent_pair_guards, {})
        self.assertNotIn(handler, bus._dedup_registrations)

    def test_plain_topics_only(self):
        bus = self.bus
        bus.on(PLAIN, handler)
        bus.on(PLAIN2, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self.assertEqual(count(bus, PLAIN2), 1)
        self.assertEqual(bus._dedup_registrations, {})

    def test_unknown_topic_is_a_noop(self):
        bus = self.bus
        bus.on(MIGRATED, handler)
        bus.on(PLAIN, handler)
        bus.remove("never.registered", handler)
        self.assertEqual(count(bus, PLAIN), 1)
        self._assert_migrated_intact()
        bus.remove(PLAIN, lambda m: None)
        self.assertEqual(count(bus, PLAIN), 1)

    def test_removed_handler_is_not_called(self):
        bus = self.bus
        calls = []

        def h(message):
            calls.append(message)

        bus.on(MIGRATED, h)
        bus.on(PLAIN, h)
        bus.remove(PLAIN, h)
        for fn in bus.emitter.listeners(PLAIN):
            fn(Message(PLAIN))
        self.assertEqual(calls, [])
    def _assert_all_empty(self):
        bus = self.bus
        self.assertEqual(count(bus, MIGRATED), 0)
        self.assertEqual(count(bus, PLAIN), 0)
        self.assertEqual(bus._dedup_registrations, {})
        self.assertEqual(bus._handler_guards, {})
        self.assertEqual(bus.wrapped_funcs, {})

    def test_collector_survives_removal_from_unrelated_topic(self):
        bus = self.bus
        bus.on_collect(MIGRATED, handler)
        bus.remove("some.other.topic", handler)
        self.assertEqual(count(bus, MIGRATED), 1)
        self.assertIn((MIGRATED, handler), bus.wrapped_funcs)
        bus.remove(MIGRATED, handler)
        self._assert_all_empty()

    def test_collector_on_migrated_then_plain_handler(self):
        bus = self.bus
        bus.on_collect(MIGRATED, handler)
        bus.on(PLAIN, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self.assertEqual(count(bus, MIGRATED), 1)
        self.assertEqual(len(bus._dedup_registrations), 1)
        self.assertEqual(len(bus._handler_guards), 1)
        self.assertEqual(len(bus.wrapped_funcs), 1)
        bus.remove(MIGRATED, handler)
        self._assert_all_empty()

    def test_plain_handler_then_collector_on_migrated(self):
        bus = self.bus
        bus.on(PLAIN, handler)
        bus.on_collect(MIGRATED, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self.assertEqual(count(bus, MIGRATED), 1)
        self.assertEqual(len(bus._dedup_registrations), 1)
        self.assertEqual(len(bus._handler_guards), 1)
        self.assertEqual(len(bus.wrapped_funcs), 1)
        bus.remove(MIGRATED, handler)
        self._assert_all_empty()

    def test_migrated_handler_then_collector_on_plain(self):
        bus = self.bus
        bus.on(MIGRATED, handler)
        bus.on_collect(PLAIN, handler)
        bus.remove(PLAIN, handler)
        self.assertEqual(count(bus, PLAIN), 0)
        self.assertEqual(bus.wrapped_funcs, {})
        self._assert_migrated_intact()
        bus.remove(MIGRATED, handler)
        self._assert_all_empty()


if __name__ == "__main__":
    unittest.main()
