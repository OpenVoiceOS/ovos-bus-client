#!/usr/bin/env python3
# each method here is a console_script defined in setup.py
# each corresponds to a cli util
import argparse
import fnmatch
import json
import queue
import subprocess
import sys
import threading
import time

from ovos_bus_client import MessageBusClient, Message
from ovos_config import Configuration
from pyee import EventEmitter

#: Seconds to wait for the messagebus before giving up. These are one-shot
#: command line tools, so a device with no bus running has to fail fast and
#: say why, instead of blocking forever on a blank terminal.
CONNECT_TIMEOUT = 10


def _help_requested():
    return any(arg in ("-h", "--help") for arg in sys.argv[1:])


def _print_help(description, usage):
    print(f"{description}\n\nUSAGE: {usage}")
    raise SystemExit(0)


def _connect(usage, in_order=False):
    """Return a connected MessageBusClient, or exit with a message.

    `usage` is echoed on failure, so the user learns what the command does as
    well as why it did not run. With `in_order` the handlers run one at a
    time, in the order the messages came. The default emitter runs them in
    threads, so two answers can change places.
    """
    client = MessageBusClient(emitter=EventEmitter()) if in_order \
        else MessageBusClient()
    client.run_in_thread()
    if not client.connected_event.is_set():
        client.connected_event.wait(CONNECT_TIMEOUT)
    if not client.connected_event.is_set():
        cfg = Configuration().get("websocket", {})
        host = cfg.get("host", "0.0.0.0")
        port = cfg.get("port", 8181)
        print(f"ERROR: could not reach the messagebus at ws://{host}:{port} "
              f"after {CONNECT_TIMEOUT} seconds.\n"
              f"Is it running? Check with: "
              f"systemctl --user status ovos-messagebus.service\n\n"
              f"USAGE: {usage}", file=sys.stderr)
        client.close()
        raise SystemExit(1)
    return client


def ovos_speak():
    usage = "ovos-speak {utterance} [lang]"
    if _help_requested():
        _print_help("Speak an utterance out loud, via the OVOS TTS service.",
                    usage)
    args_count = len(sys.argv)
    if args_count == 2:
        utt = sys.argv[1]
        lang = Configuration().get("lang", "en-us")
    elif args_count == 3:
        utt = sys.argv[1]
        lang = sys.argv[2]
    else:
        print(f"USAGE: {usage}")
        raise SystemExit(2)
    client = _connect(usage)
    client.emit(Message("speak", {"utterance": utt, "lang": lang}))
    time.sleep(0.5)  # avoids crash in c++ bus server
    client.close()


def ovos_say_to():
    usage = "ovos-say-to {utterance} [lang]"
    if _help_requested():
        _print_help("Inject an utterance as if the user had spoken it, "
                    "skipping the microphone and STT.", usage)
    args_count = len(sys.argv)
    if args_count == 2:
        utt = sys.argv[1]
        lang = Configuration().get("lang", "en-us")
    elif args_count == 3:
        utt = sys.argv[1]
        lang = sys.argv[2]
    else:
        print(f"USAGE: {usage}")
        raise SystemExit(2)
    client = _connect(usage)
    client.emit(Message("recognizer_loop:utterance", {"utterances": [utt], "lang": lang}))
    time.sleep(0.5)  # avoids crash in c++ bus server
    client.close()


def ovos_listen():
    usage = "ovos-listen"
    if _help_requested():
        _print_help("Trigger the listener, as if the wake word had been "
                    "spoken.", usage)
    client = _connect(usage)
    client.emit(Message("mycroft.mic.listen"))
    time.sleep(0.5)  # avoids crash in c++ bus server
    client.close()


def _close(client):
    """Close the client after its last message had time to leave."""
    time.sleep(0.5)  # avoids crash in c++ bus server
    client.close()


def _json_object(text):
    """argparse type: the data of a message, a JSON object."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"not valid JSON: {e}")
    if not isinstance(data, dict):
        raise argparse.ArgumentTypeError("the data must be a JSON object: {...}")
    return data


def _contains(text, wanted):
    return wanted.casefold() in text.casefold()


class _Turn:
    """What the assistant does with one utterance, heard on the bus.

    It is over when the utterance is handled, or when a skill asks something
    back: that skill is not done until it has the answer, which is the next
    utterance.
    """
    def __init__(self, client):
        self.said = []
        self.skill_id = None
        self.understood = True
        self.over = threading.Event()
        client.on("ovos.intent.matched", self._on_matched)
        client.on("ovos.intent.unmatched", self._on_unmatched)
        client.on("ovos.utterance.speak", self._on_speak)
        client.on("ovos.utterance.handled", self._on_handled)

    @staticmethod
    def _ours(message):
        # a satellite or another client talks in a session of its own
        session = message.context.get("session") or {}
        return session.get("session_id", "default") == "default"

    def _on_matched(self, message):
        if self._ours(message):
            self.skill_id = message.data.get("skill_id") or self.skill_id

    def _on_unmatched(self, message):
        if self._ours(message):
            self.understood = False

    def _on_speak(self, message):
        if not self._ours(message):
            return
        self.skill_id = self.skill_id or message.context.get("skill_id")
        self.said.append(message.data.get("utterance", ""))
        print(self.said[-1], flush=True)
        if message.data.get("expect_response"):
            self.over.set()

    def _on_handled(self, message):
        if self._ours(message):
            self.over.set()


def ovos_ask():
    parser = argparse.ArgumentParser(
        prog="ovos-ask", allow_abbrev=False,
        description="Send an utterance as if the user had spoken it, and "
                    "print what the assistant answers. Ends when the "
                    "utterance is handled, or when a skill asks something "
                    "back: the next ovos-ask is then the answer.",
        epilog="Exit code: 0 it was answered as expected, 1 it was not "
               "understood, took too long or did not meet --skill or "
               "--expect, 2 wrong usage.")
    parser.add_argument("utterance")
    parser.add_argument("lang", nargs="?", help="default: the configured one")
    parser.add_argument("--skill", metavar="TEXT",
                        help="fail unless the skill_id that took it has TEXT in it")
    parser.add_argument("--expect", metavar="TEXT",
                        help="fail unless an answer has TEXT in it")
    parser.add_argument("--timeout", type=float, default=30, metavar="SECONDS",
                        help="how long to wait (default: %(default)g)")
    args = parser.parse_args(sys.argv[1:])

    client = _connect(parser.format_usage().strip(), in_order=True)
    turn = _Turn(client)
    lang = args.lang or Configuration().get("lang", "en-us")
    client.emit(Message("recognizer_loop:utterance",
                        {"utterances": [args.utterance], "lang": lang}))
    in_time = turn.over.wait(args.timeout)
    client.close()

    problems = []
    if not in_time:
        problems.append(f"not handled after {args.timeout:g} seconds")
    elif not turn.understood:
        problems.append("not understood")
    if args.skill and not _contains(turn.skill_id or "", args.skill):
        problems.append(f"expected skill {args.skill!r}, got {turn.skill_id}")
    if args.expect and not any(_contains(a, args.expect) for a in turn.said):
        problems.append(f"no answer with {args.expect!r}")
    for problem in problems:
        print(f"ovos-ask: {problem}", file=sys.stderr)
    raise SystemExit(1 if problems else 0)


def ovos_wait_for():
    parser = argparse.ArgumentParser(
        prog="ovos-wait-for", allow_abbrev=False,
        usage="ovos-wait-for [-h] [--match TEXT] [--timeout SECONDS] "
              "type [-- command ...]",
        description="Wait for a message on the bus and print it as JSON. "
                    "A command after -- is started when the wait has begun, "
                    "so a quick reply to it is not missed.",
        epilog="Exit code: 0 the message came, 1 it did not, 2 wrong usage.")
    parser.add_argument("type", help="message type, such as ovos.utterance.speak")
    parser.add_argument("--match", metavar="TEXT",
                        help="only a message with TEXT in its data")
    parser.add_argument("--timeout", type=float, default=30, metavar="SECONDS",
                        help="how long to wait (default: %(default)g)")
    argv, command = sys.argv[1:], []
    if "--" in argv:
        split = argv.index("--")
        argv, command = argv[:split], argv[split + 1:]
    args = parser.parse_args(argv)

    client = _connect(parser.format_usage().strip(), in_order=True)
    found = queue.Queue()

    def on_message(message):
        data = json.dumps(message.data, ensure_ascii=False)
        if not args.match or _contains(data, args.match):
            found.put(message)

    client.on(args.type, on_message)
    deadline = time.monotonic() + args.timeout
    try:
        if command:
            # its output is not the message, so it does not go to stdout
            process = subprocess.Popen(command, stdout=sys.stderr)
        message = found.get(timeout=max(0, deadline - time.monotonic()))
        if command:
            process.wait()
    except OSError as e:
        print(f"ovos-wait-for: {e}", file=sys.stderr)
        raise SystemExit(1)
    except queue.Empty:
        print(f"ovos-wait-for: no {args.type} after {args.timeout:g} seconds",
              file=sys.stderr)
        raise SystemExit(1)
    finally:
        client.close()
    print(json.dumps({"type": message.msg_type, "data": message.data,
                      "context": message.context}, ensure_ascii=False))


def ovos_bus():
    parser = argparse.ArgumentParser(
        prog="ovos-bus", allow_abbrev=False,
        description="Send a message on the bus, or see the messages on it.")
    commands = parser.add_subparsers(dest="command", required=True)
    emit = commands.add_parser("emit", help="send one message")
    emit.add_argument("type")
    emit.add_argument("data", nargs="?", type=_json_object, default={},
                      help="a JSON object (default: {})")
    listen = commands.add_parser(
        "listen", help="print messages as JSON, one on each line, until Ctrl-C")
    listen.add_argument("types", nargs="*", metavar="type",
                        help="only these types; * and ? are wildcards")
    listen.add_argument("-n", "--count", type=int, metavar="N",
                        help="stop after N messages")
    args = parser.parse_args(sys.argv[1:])

    client = _connect(parser.format_usage().strip(), in_order=True)
    if args.command == "emit":
        client.emit(Message(args.type, args.data))
        _close(client)
        return

    # "message" is each frame as it came, so a message that is sent under both
    # its names is seen under both
    frames = queue.Queue()
    client.on("message", frames.put)
    seen = 0
    try:
        while args.count is None or seen < args.count:
            frame = frames.get()
            message = Message.deserialize(frame)
            if args.types and not any(fnmatch.fnmatchcase(message.msg_type, t)
                                      for t in args.types):
                continue
            print(frame, flush=True)
            seen += 1
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    finally:
        client.close()


def ovos_stop():
    usage = "ovos-stop"
    if _help_requested():
        _print_help("Stop what the assistant is doing, as if the user had "
                    "said stop.", usage)
    client = _connect(usage)
    client.emit(Message("mycroft.stop"))
    _close(client)


def ovos_status():
    parser = argparse.ArgumentParser(
        prog="ovos-status", allow_abbrev=False,
        description="Ask the OVOS services on the bus if they are ready.",
        epilog="Exit code: 0 all are ready, 1 one is not, 2 wrong usage.")
    parser.add_argument("services", nargs="*", metavar="service",
                        help="default: skills audio voice")
    parser.add_argument("--wait", type=float, default=0, metavar="SECONDS",
                        help="wait up to SECONDS for them to be ready")
    args = parser.parse_args(sys.argv[1:])

    client = _connect(parser.format_usage().strip())
    deadline = time.monotonic() + args.wait
    states = {}
    pending = args.services or ["skills", "audio", "voice"]
    while True:
        for service in pending:
            reply = client.wait_for_response(
                Message(f"mycroft.{service}.is_ready"), timeout=1)
            states[service] = ("no answer" if reply is None else
                               "ready" if reply.data.get("status") else
                               "not ready")
        pending = [s for s in pending if states[s] != "ready"]
        if not pending or time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    client.close()
    for service, state in states.items():
        print(f"{service}: {state}")
    raise SystemExit(1 if pending else 0)


def simple_cli():
    usage = "ovos-simple-cli [lang]"
    if _help_requested():
        _print_help("Talk to the assistant from the terminal. Type ':exit' "
                    "to quit.", usage)
    args_count = len(sys.argv)
    if args_count == 1:
        lang = Configuration().get("lang", "en-us")
    elif args_count == 2:
        lang = sys.argv[1]
    else:
        print(f"USAGE: {usage}")
        return

    client = _connect(usage)
    lang = lang or Configuration().get("lang", "en-us")

    from ovos_bus_client.session import SessionManager, Session
    sess = SessionManager.get_default_session()

    while True:
        try:
            utt = input("Say:")
            if utt == ":exit":
                break
            client.emit(Message("recognizer_loop:utterance",
                                {"utterances": [utt], "lang": lang},
                                {"session": sess.serialize()}))
            time.sleep(0.5)  # avoids crash in c++ bus server
        except KeyboardInterrupt:
            break

    client.close()


if __name__ == "__main__":
    simple_cli()
