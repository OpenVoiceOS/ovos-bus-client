# Testing

<!-- agent-hint
covers: FakeBus, record emits, fake responders, SessionManager between tests, GUI assertions
source: ovos_bus_client/session.py, ovos_bus_client/apis/gui.py; ovos-utils: ovos_utils/fakebus.py
generated: no
verify: python3 docs/check_examples.py
see: patterns.md, session.md
-->

Test code that uses the bus with `FakeBus`, from `ovos-utils`. It needs no server and no socket.

```python
from ovos_utils.fakebus import FakeBus
from ovos_bus_client import Message

bus = FakeBus()

received = []
bus.on("speak", received.append)
bus.emit(Message("speak", {"utterance": "hi"}))

assert received[0].data["utterance"] == "hi"
```

`emit` calls the handlers on the calling thread, before it returns. `FakeBus` puts a session in the context of a message that has none. It has no `connected_event`, `on_collect` or `collect_responses`.

## Record each message

```python
class RecordingBus(FakeBus):
    def __init__(self):
        super().__init__()
        self.emitted = []

    def emit(self, message):
        self.emitted.append(message)
        super().emit(message)
```

## Answer a request

```python
bus.on("my.question", lambda message: bus.emit(message.response({"answer": 42})))

reply = bus.wait_for_response(Message("my.question"), timeout=1.0)
assert reply.data["answer"] == 42
```

## Reset the default session

`SessionManager` is one object for the whole process, so a test can change what the next test sees.

```python
import pytest
from ovos_bus_client.session import SessionManager

@pytest.fixture(autouse=True)
def clean_default_session():
    SessionManager.reset_default_session()
    yield
    SessionManager.reset_default_session()
```

## Assert the context

Routing and session errors show in `context`, not in `data`:

```python
message = bus.emitted[-1]
assert message.context["session"]["session_id"] == "kitchen"
```

## GUI messages

```python
from ovos_bus_client.apis.gui import GUIInterface

seen = []
bus.on("gui.value.set", seen.append)

gui = GUIInterface("t.skill", bus=bus)
gui["temperature"] = 24
gui.show_page("weather")

assert seen[0].data["temperature"] == 24
assert seen[0].data["__from"] == "t.skill"
```

## A real server

For a test of the socket itself, start [`ovos-messagebus`](https://github.com/OpenVoiceOS/ovos-messagebus) in a subprocess and connect a `MessageBusClient`.

---
[← Prev](patterns.md) · [Home](index.md) · [Next →](migration.md)
