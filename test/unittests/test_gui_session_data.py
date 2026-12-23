"""GUIInterface keeps the page data and the pages of each session apart (OVOS-GUI-1 3.3, 5.1)."""
import gc
import time
import weakref
from threading import Barrier, Thread

import pytest
from ovos_utils.fakebus import FakeBus

from ovos_bus_client.apis import gui as gui_module
from ovos_bus_client.apis.gui import GUIInterface
from ovos_bus_client.message import Message
from ovos_bus_client.session import Session

OVERLAPS = [("kitchen", "office"), ("office", "kitchen"),
            ("default", "kitchen"), ("kitchen", "default")]


class Value:
    """A page value that a weak reference can follow."""


def ask(session_id, **data):
    return Message("test.ask", data, {"session": Session(session_id).serialize()})


def run(message, action):
    """Call ``action`` as a handler of ``message`` does."""
    return action()


@pytest.fixture
def bus():
    return FakeBus()


@pytest.fixture
def gui(bus):
    interface = GUIInterface("test.skill", bus=bus, config={})
    yield interface
    interface.shutdown()


@pytest.fixture
def sent(bus):
    """(session_id, message type, data) of each GUI message, in order."""
    messages = []
    for topic in ("gui.value.set", "gui.page.show", "gui.clear.namespace",
                  "mycroft.gui.screen.close"):
        bus.on(topic, lambda m: messages.append(
            (m.context["session"]["session_id"], m.msg_type, m.data)))
    return messages


def images(sent):
    return [(session, data.get("image")) for session, topic, data in sent
            if topic == "gui.value.set"]


@pytest.mark.parametrize("first,second", OVERLAPS)
def test_a_page_shows_the_data_of_its_own_session(bus, gui, sent, first, second):
    def handler(message):
        gui["image"] = message.data["image"]
        if message.data.get("interrupt"):  # answered before the first page shows
            bus.emit(ask(second, image=f"{second}.png"))
        gui.show_page("Image")

    bus.on("test.ask", handler)
    bus.emit(ask(first, image=f"{first}.png", interrupt=True))
    assert images(sent) == [(second, f"{second}.png"), (first, f"{first}.png")]


@pytest.mark.parametrize("first,second", OVERLAPS)
def test_an_update_sends_only_the_data_of_its_own_session(gui, sent, first, second):
    for session in (first, second):
        run(ask(session), lambda: gui.show_text(f"text of {session}"))
    sent.clear()

    run(ask(first), lambda: gui.__setitem__("title", "new"))
    (session, _, data), = sent
    assert (session, data["text"], data["title"]) == (first, f"text of {first}", "new")


def test_two_threads_at_the_same_time(gui, sent):
    barrier = Barrier(2, timeout=30)

    def handler(message):
        for n in range(50):
            gui["image"] = f"{message.data['room']} {n}"
            barrier.wait()  # both sessions wrote, neither showed its page
            gui.show_page("Image")
            barrier.wait()
            gui.clear()

    threads = [Thread(target=handler, args=(ask(room, room=room),))
               for room in ("kitchen", "office")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    shown = images(sent)
    for room in ("kitchen", "office"):
        assert [i for s, i in shown if s == room] == [f"{room} {n}" for n in range(50)]


@pytest.mark.parametrize("first,second", OVERLAPS)
def test_pages_and_index_belong_to_the_session(gui, first, second):
    run(ask(first), lambda: gui.show_pages(["A", "B"], index=1))
    run(ask(second), lambda: gui.show_page("C"))

    assert run(ask(first), lambda: (gui.pages, gui.current_page_idx, gui.page)) == (["A", "B"], 1, "B")
    assert run(ask(second), lambda: (gui.pages, gui.current_page_idx, gui.page)) == (["C"], 0, "C")


@pytest.mark.parametrize("first,second", OVERLAPS)
@pytest.mark.parametrize("close", ["clear", "release"])
def test_closing_one_session_keeps_the_other(gui, sent, close, first, second):
    for session in (first, second):
        run(ask(session), lambda: gui.show_text(f"text of {session}"))
    sent.clear()

    run(ask(first), getattr(gui, close))
    assert {session for session, _, _ in sent} == {first}
    assert run(ask(first), lambda: ("text" in gui, gui.page)) == (False, None)
    assert run(ask(second), lambda: (gui["text"], gui.page)) == (f"text of {second}", "SYSTEM_TextFrame")


def test_a_value_set_by_a_screen_stays_in_its_session(bus, gui):
    bus.emit(Message("test.skill.set", {"volume": 3}, {"session": {"session_id": "kitchen"}}))
    assert run(ask("kitchen"), lambda: gui.get("volume")) == 3
    assert run(ask("office"), lambda: gui.get("volume")) is None
    assert gui.get("volume") is None


def test_the_default_session_is_one_with_or_without_a_message(gui, sent):
    gui["a"] = 1
    run(Message("no.session"), lambda: gui.__setitem__("b", 2))
    run(Message("empty.session", {}, {"session": {}}), lambda: gui.__setitem__("c", 3))
    run(ask("default"), lambda: gui.show_page("Page"))
    session, _, data = sent[0]
    assert (session, data["a"], data["b"], data["c"]) == ("default", 1, 2, 3)

    run(ask("kitchen"), lambda: gui.show_page("Page"))
    assert sent[-2][0] == "kitchen" and not {"a", "b", "c"} & set(sent[-2][2])


def test_the_session_of_the_bus_client_is_one_with_or_without_a_message(sent, bus):
    bus.session_id = "satellite"
    gui = GUIInterface("test.skill", bus=bus, config={})
    gui["a"] = 1
    run(ask("satellite"), lambda: gui.show_page("Page"))
    assert (sent[0][0], sent[0][2]["a"]) == ("satellite", 1)
    gui.shutdown()


@pytest.mark.parametrize("depth", range(14))
def test_data_and_session_agree_at_each_call_depth(gui, sent, depth):
    """The search for the handled message has a limit; no call may find it for
    the data and miss it for the session of the GUI message."""
    def deeper(n):
        if n:
            return deeper(n - 1)
        gui["image"] = "kitchen.png"
        gui.show_text("kitchen text")
        gui["title"] = "kitchen title"

    def handler(message):
        gui["secret"] = "kitchen"
        deeper(depth)

    gui["secret"] = "default"
    handler(ask("kitchen"))
    assert sent
    for session, topic, data in sent:
        if topic == "gui.value.set":
            assert data["secret"] == session


def _write(gui, session_id):
    value = Value()
    run(ask(session_id), lambda: gui.__setitem__("value", value))
    return weakref.ref(value)


def _alive(refs):
    gc.collect()
    return sum(ref() is not None for ref in refs)


@pytest.mark.parametrize("close", ["clear", "release", "shutdown"])
def test_a_closed_session_leaves_no_data(gui, close):
    ref = _write(gui, "kitchen")
    assert _alive([ref]) == 1
    run(ask("kitchen"), getattr(gui, close))
    assert _alive([ref]) == 0


def test_the_data_of_an_unused_session_is_dropped(gui, monkeypatch):
    monkeypatch.setattr(gui_module, "SESSION_DATA_TTL", 0.2)
    refs = [_write(gui, "kitchen"), _write(gui, "office")]
    own = Value()
    gui["value"] = own
    deadline = time.monotonic() + 30
    while _alive(refs) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _alive(refs) == 0
    assert gui["value"] is own  # the session of the device does not expire


def test_the_number_of_remote_sessions_is_bounded(gui, monkeypatch):
    monkeypatch.setattr(gui_module, "MAX_REMOTE_SESSIONS", 3)
    refs = [_write(gui, f"client {n}") for n in range(3)]
    run(ask("client 0"), lambda: gui.get("value"))  # client 1 is now the oldest
    refs.append(_write(gui, "client 3"))
    gc.collect()
    assert [ref() is not None for ref in refs] == [True, False, True, True]
