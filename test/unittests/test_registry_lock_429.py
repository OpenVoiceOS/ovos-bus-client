"""The handler registries of MessageBusClient take one lock.

on(), once(), on_collect(), remove() and remove_all_listeners() from two
threads raise no error and leave no stale entry. Dispatch does not take the
lock, so a handler may register or remove a handler, and a registration does
not wait for a running handler.
"""
import sys
import threading
import time
import unittest

from ovos_bus_client.client.client import MessageBusClient
from ovos_bus_client.message import Message

PLAIN = "plain.a"
MIG = "recognizer_loop:utterance"
INTENT = "skill.x:intent.y"


def handler(message):
    pass


class TestRegistryLock(unittest.TestCase):
    def setUp(self):
        self.bus = MessageBusClient()
        self.bus.emit = lambda message: None

    def _churn(self, topic, seconds=2.0):
        """One thread registers and removes, one removes all; return the errors."""
        errors = []
        stop = time.monotonic() + seconds

        def loop(step):
            while time.monotonic() < stop:
                try:
                    step()
                except Exception as e:  # the test reports each of them
                    errors.append(repr(e))

        def register_and_remove():
            self.bus.on_collect(topic, handler)
            self.bus.remove(topic, handler)

        threads = [threading.Thread(target=loop, args=(register_and_remove,)),
                   threading.Thread(target=loop, args=(lambda: self.bus.remove_all_listeners(topic),))]
        interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-5)
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            sys.setswitchinterval(interval)
        return errors

    def _assert_clean(self, topic):
        self.bus.remove_all_listeners(topic)
        self.assertEqual(self.bus.emitter.listeners(topic), [])
        self.assertEqual(self.bus.wrapped_funcs, {})
        self.assertEqual(self.bus._dedup_registrations, {})
        self.assertEqual(self.bus._handler_guards, {})
        self.assertEqual(self.bus._intent_pair_guards, {})

    def test_two_threads_on_an_intent_topic(self):
        self.assertEqual(self._churn(INTENT), [])
        self._assert_clean(INTENT)

    def test_two_threads_on_a_migrated_topic(self):
        self.assertEqual(self._churn(MIG), [])
        self._assert_clean(MIG)

    def test_two_threads_on_a_plain_topic(self):
        self.assertEqual(self._churn(PLAIN), [])
        self._assert_clean(PLAIN)

    def test_a_handler_can_register_and_remove_handlers(self):
        # the client runs handlers on a pool, so the test waits for each
        seen = []
        registered, done = threading.Event(), threading.Event()

        def late(message):
            seen.append("late")
            done.set()

        def first(message):
            seen.append("first")
            self.bus.remove(MIG, first)
            self.bus.on(MIG, late)
            self.bus.once(INTENT, late)
            self.bus.remove_all_listeners(INTENT)
            registered.set()

        self.bus.on(MIG, first)
        self.bus.emitter.emit(MIG, Message(MIG))
        self.assertTrue(registered.wait(5))
        self.bus.emitter.emit(MIG, Message(MIG))
        self.assertTrue(done.wait(5))
        self.assertEqual(seen, ["first", "late"])

    def test_a_registration_does_not_wait_for_a_running_handler(self):
        running, release = threading.Event(), threading.Event()

        def slow(message):
            running.set()
            release.wait(5)

        self.bus.once(MIG, slow)
        dispatch = threading.Thread(target=self.bus.emitter.emit, args=(MIG, Message(MIG)))
        dispatch.start()
        self.addCleanup(dispatch.join)
        self.addCleanup(release.set)
        self.assertTrue(running.wait(5))

        registered = threading.Thread(target=self.bus.on, args=(MIG, handler))
        registered.start()
        registered.join(2)
        self.assertFalse(registered.is_alive())


if __name__ == "__main__":
    unittest.main()
