"""ovos-ask, ovos-wait-for, ovos-bus, ovos-stop and ovos-status.

They run here against a client that answers as a bus would, with the real
emitter rules of the scripts: what a test sends arrives in that order.
"""
import contextlib
import io
import json
import sys
import threading
import unittest
from unittest import mock

from pyee import EventEmitter

from ovos_bus_client import Message, scripts


class _Bus:
    """A connected client. `replies` maps a sent type to what comes back."""

    def __init__(self, replies=None):
        self.replies = replies or {}
        self.emitter = EventEmitter()
        self.connected_event = threading.Event()
        self.connected_event.set()
        self.sent = []
        self.closed = False
        self.on = self.emitter.on

    def run_in_thread(self):
        pass

    def close(self):
        self.closed = True

    def emit(self, message):
        self.sent.append(message)
        for reply in self.replies.get(message.msg_type, []):
            self.arrive(reply)

    def arrive(self, message):
        self.emitter.emit("message", message.serialize())
        self.emitter.emit(message.msg_type, message)


def speak(text, session="default", **data):
    return Message("ovos.utterance.speak", {"utterance": text, **data},
                   {"skill_id": "tea.test", "session": {"session_id": session}})


MATCHED = Message("ovos.intent.matched", {"skill_id": "tea.test"})
UNMATCHED = Message("ovos.intent.unmatched")
HANDLED = Message("ovos.utterance.handled")


def run(func, *argv, bus=None):
    """(exit code, stdout, stderr) of a command."""
    out, err, code = io.StringIO(), io.StringIO(), 0
    with mock.patch.object(scripts, "MessageBusClient", return_value=bus), \
            mock.patch.object(scripts.time, "sleep"), \
            mock.patch.object(sys, "argv", [func.__name__, *argv]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            func()
        except SystemExit as e:
            code = e.code or 0
    if bus is not None:
        assert bus.closed, "the client must be closed"
    return code, out.getvalue(), err.getvalue()


def asked(*messages):
    return _Bus({"recognizer_loop:utterance": messages})


class TestAsk(unittest.TestCase):
    def test_prints_the_answers_in_order(self):
        bus = asked(MATCHED, speak("Not yet."), speak("Two minutes."), HANDLED)
        code, out, _ = run(scripts.ovos_ask, "is it ready", "en-us", bus=bus)
        self.assertEqual((code, out), (0, "Not yet.\nTwo minutes.\n"))
        self.assertEqual(bus.sent[0].data,
                         {"utterances": ["is it ready"], "lang": "en-us"})

    def test_handlers_run_in_the_order_the_messages_came(self):
        with mock.patch.object(scripts, "MessageBusClient") as client:
            scripts._connect("", in_order=True)
        self.assertIs(type(client.call_args.kwargs["emitter"]), EventEmitter)

    def test_checks(self):
        for argv, code in ((["--skill", "tea", "--expect", "TWO"], 0),
                           (["--skill", "clock"], 1),
                           (["--expect", "coffee"], 1)):
            with self.subTest(argv=argv):
                bus = asked(MATCHED, speak("Two minutes."), HANDLED)
                self.assertEqual(
                    run(scripts.ovos_ask, "is it ready", *argv, bus=bus)[0], code)

    def test_not_understood(self):
        code, _, err = run(scripts.ovos_ask, "blorp",
                           bus=asked(UNMATCHED, HANDLED))
        self.assertEqual(code, 1)
        self.assertIn("not understood", err)

    def test_not_handled_in_time(self):
        code, _, err = run(scripts.ovos_ask, "hi", "--timeout", "0.01",
                           bus=asked(MATCHED))
        self.assertEqual(code, 1)
        self.assertIn("not handled after 0.01 seconds", err)

    def test_a_question_back_ends_the_turn(self):
        # the skill is not done until it has the answer, so no "handled" comes
        bus = asked(MATCHED, speak("What kind?", expect_response=True))
        code, out, _ = run(scripts.ovos_ask, "make tea", bus=bus)
        self.assertEqual((code, out), (0, "What kind?\n"))

    def test_other_sessions_are_left_out(self):
        elsewhere = Message("ovos.utterance.handled", {},
                            {"session": {"session_id": "kitchen"}})
        bus = asked(MATCHED, speak("Dinner!", session="kitchen"), elsewhere,
                    speak("Not yet."), HANDLED)
        self.assertEqual(run(scripts.ovos_ask, "is it ready", bus=bus)[1],
                         "Not yet.\n")


class TestWaitFor(unittest.TestCase):
    def wait(self, bus, *argv):
        # the command after -- is what makes the bus answer
        def start(command, **_):
            bus.emit(Message(command[0]))
            return mock.Mock()
        with mock.patch.object(scripts.subprocess, "Popen", side_effect=start):
            return run(scripts.ovos_wait_for, *argv, bus=bus)

    def test_a_quick_reply_to_the_command_is_not_missed(self):
        bus = _Bus({"go": [speak("Not yet."), speak("Two minutes.")]})
        code, out, _ = self.wait(bus, "ovos.utterance.speak", "--match",
                                 "TWO", "--", "go")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["data"]["utterance"], "Two minutes.")

    def test_no_message(self):
        code, out, err = self.wait(_Bus(), "foo", "--timeout", "0.01")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no foo after 0.01 seconds", err)

    def test_a_command_that_does_not_exist(self):
        with mock.patch.object(scripts.subprocess, "Popen",
                               side_effect=FileNotFoundError("/no/such/command")):
            code, _, err = run(scripts.ovos_wait_for, "foo", "--",
                               "/no/such/command", bus=_Bus())
        self.assertEqual(code, 1)
        self.assertIn("/no/such/command", err)


class TestBus(unittest.TestCase):
    def test_emit(self):
        bus = _Bus()
        self.assertEqual(
            run(scripts.ovos_bus, "emit", "foo", '{"a": 1}', bus=bus)[0], 0)
        self.assertEqual((bus.sent[0].msg_type, bus.sent[0].data),
                         ("foo", {"a": 1}))

    def test_emit_wants_a_json_object(self):
        for data in ("{a: 1}", "[1]"):
            with self.subTest(data=data):
                self.assertEqual(run(scripts.ovos_bus, "emit", "foo", data)[0], 2)

    def test_listen(self):
        bus = _Bus()
        on = bus.on

        def subscribe(event, handler):
            on(event, handler)
            for kind in ("bar", "foo.one", "foo.two", "foo.three"):
                bus.arrive(Message(kind))
        bus.on = subscribe
        code, out, _ = run(scripts.ovos_bus, "listen", "-n", "2", "foo.*", bus=bus)
        self.assertEqual(code, 0)
        self.assertEqual([json.loads(line)["type"] for line in out.splitlines()],
                         ["foo.one", "foo.two"])


class TestStop(unittest.TestCase):
    def test_stop(self):
        bus = _Bus()
        self.assertEqual(run(scripts.ovos_stop, bus=bus)[0], 0)
        self.assertEqual([m.msg_type for m in bus.sent], ["mycroft.stop"])


class TestStatus(unittest.TestCase):
    def status(self, answers, *argv):
        bus = _Bus()

        def ask(message, timeout):
            answer = answers[message.msg_type.split(".")[1]].pop(0)
            return None if answer is None else Message("x", {"status": answer})
        bus.wait_for_response = ask
        return run(scripts.ovos_status, *argv, bus=bus)[:2]

    def test_all_ready(self):
        self.assertEqual(
            self.status({"skills": [True], "audio": [True], "voice": [True]}),
            (0, "skills: ready\naudio: ready\nvoice: ready\n"))

    def test_one_is_not(self):
        self.assertEqual(self.status({"skills": [False], "gui": [None]},
                                     "skills", "gui"),
                         (1, "skills: not ready\ngui: no answer\n"))

    def test_wait_asks_again_only_those_that_are_not_ready(self):
        self.assertEqual(
            self.status({"skills": [None, False, True], "audio": [True]},
                        "skills", "audio", "--wait", "30"),
            (0, "skills: ready\naudio: ready\n"))


class TestAll(unittest.TestCase):
    COMMANDS = [(scripts.ovos_ask, ["hi"]), (scripts.ovos_wait_for, ["foo"]),
                (scripts.ovos_bus, ["emit", "foo"]), (scripts.ovos_stop, []),
                (scripts.ovos_status, [])]

    def test_unreachable_bus(self):
        for func, argv in self.COMMANDS:
            with self.subTest(func.__name__):
                bus = _Bus()
                bus.connected_event = mock.Mock()
                bus.connected_event.is_set.return_value = False
                code, _, err = run(func, *argv, bus=bus)
                self.assertEqual(code, 1)
                self.assertIn("could not reach the messagebus", err)

    def test_help_never_touches_the_bus(self):
        for func, _ in self.COMMANDS:
            with self.subTest(func.__name__):
                # MessageBusClient() would give None, and fail
                self.assertEqual(run(func, "--help")[0], 0)


if __name__ == "__main__":
    unittest.main()
