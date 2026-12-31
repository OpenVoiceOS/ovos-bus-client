# Patterns

<!-- agent-hint
covers: request and reply, collect, derived messages, sessions for many users, connection events
source: ovos_bus_client/client/client.py, ovos_bus_client/client/waiter.py, ovos_bus_client/message.py, ovos_bus_client/session.py
generated: no
verify: python3 docs/check_examples.py
see: client.md, waiter_and_collector.md, session.md
-->

Each recipe uses `bus`, a connected [`MessageBusClient`](client.md), and `from ovos_bus_client import Message`.

## Request and reply

```python
reply = bus.wait_for_response(Message("my.weather.get", {"city": "Porto"}), timeout=3.0)

def on_weather(message):
    bus.emit(message.response({"temperature": 21}))

bus.on("my.weather.get", on_weather)
```

`response` uses the topic `my.weather.get.response`, which `wait_for_response` expects.

## Ask all handlers

Use [`on_collect` and `collect_responses`](waiter_and_collector.md#answer-a-question) when more than one component can answer. Filter on `succeeded`.

## Keep the routing

Do not build an answer from nothing. Derive it from the request:

```python
def on_request(message):
    bus.emit(message.reply("my.answer", {"value": 1}))    # to the sender
    bus.emit(message.forward("my.event", {"value": 1}))   # same direction
```

Both keep the context, and so the session. See [Derivations](messages.md#derivations).

## One session for each user

A service with many users keeps its own sessions. `SessionManager` does not store named sessions.

```python
from ovos_bus_client.session import Session

sessions = {}

def ask(user_id, text):
    session = sessions.setdefault(user_id, Session(session_id=user_id))
    bus.emit(Message("recognizer_loop:utterance",
                     {"utterances": [text], "lang": session.lang},
                     {"session": session.serialize()}))

def on_speak(message):
    session = Session.from_message(message)
    if session.session_id in sessions:
        sessions[session.session_id] = session

bus.on("speak", on_speak)
```

## Wait for an event

Make the waiter before the action, or a fast event is lost:

```python
from ovos_bus_client.client.waiter import MessageWaiter

waiter = MessageWaiter(bus, "recognizer_loop:audio_output_end")
bus.emit(Message("speak", {"utterance": "Hello"}))
done = waiter.wait(timeout=30)
```

## Connection events

`MessageBusClient` reconnects after a lost connection. Subscribe to the local events to follow it:

```python
bus.on("open", lambda: print("connected"))
bus.on("close", lambda: print("closed"))
bus.on("reconnecting", lambda: print("reconnecting"))
```

See [Reconnect](client.md#reconnect). The [async client](async_client.md) does not reconnect.

## Long work

Handlers run in a thread pool. Give slow work its own thread or queue, so that it does not hold the pool.

## See all traffic

```python
bus.on("message", lambda raw: print(raw))
```

`message` carries the JSON string of each received message. It skips the [marked copies](namespace-migration.md).

## Test

Use [`FakeBus`](testing.md) in tests.

---
[← Prev](scripts.md) · [Home](index.md) · [Next →](testing.md)
