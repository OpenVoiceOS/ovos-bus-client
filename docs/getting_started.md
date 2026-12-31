# Getting started

<!-- agent-hint
covers: connect, emit, subscribe, wait for one reply, collect replies, read a session
source: ovos_bus_client/client/client.py, ovos_bus_client/client/collector.py, ovos_bus_client/session.py
generated: no
verify: python3 docs/check_examples.py
see: client.md, waiter_and_collector.md
-->

This page goes from an empty file to a program that asks the bus a question and reads the answer. You need a running messagebus server, for example [ovos-messagebus](https://github.com/OpenVoiceOS/ovos-messagebus). The [README](../README.md) has the install commands.

## Connect and emit

```python
from ovos_bus_client import MessageBusClient, Message

bus = MessageBusClient()
bus.run_in_thread()
bus.connected_event.wait(timeout=10)

bus.emit(Message("speak", {"utterance": "hello"}))
```

`run_in_thread()` runs the connection on a background thread. `connected_event` is set while the socket is open. Call `bus.close()` when the program ends.

## Receive messages

```python
def on_speak(message):
    print("OVOS said:", message.data["utterance"])

bus.on("speak", on_speak)
```

`bus.on` takes any topic name. `bus.once` calls the handler one time. `bus.remove("speak", on_speak)` removes the handler. The literal name `"message"` receives each message as a JSON string.

## Ask for one reply

```python
reply = bus.wait_for_response(Message("ovos.languages.stt"), timeout=3.0)
if reply is not None:
    print(reply.data)
```

`wait_for_response` sends the message and waits for `<topic>.response`. It returns `None` after the timeout. Pass `reply_type=` when the answer has a different topic.

## Ask many handlers

```python
results = bus.collect_responses(
    Message("my.skill.question", {"q": "who is Socrates"}),
    min_timeout=0.5,
    max_timeout=3.0,
)
for response in results:
    if response.data.get("succeeded"):
        print(response.data)
```

The handlers register with `bus.on_collect`. [Waiters and collectors](waiter_and_collector.md) shows the protocol.

## Read the session

Messages carry the state of a conversation in `context["session"]`:

```python
from ovos_bus_client import Message
from ovos_bus_client.session import SessionManager

def on_utterance(message: Message):
    session = SessionManager.get(message)
    print(session.session_id, session.lang)

bus.on("recognizer_loop:utterance", on_utterance)
```

See [Sessions](session.md).

---
[Home](index.md) · [Next →](concepts.md)
