# Core concepts

<!-- agent-hint
covers: the bus model, the message envelope, the context keys, the security boundary, the specifications and their differences
source: ovos_bus_client/message.py, ovos_bus_client/client/client.py, ovos_bus_client/session.py
generated: no
verify: python3 docs/check_examples.py
see: messages.md, session.md
-->

This page explains what travels on the bus and what this package does with it.

## The bus

OVOS components do not call each other. Each one opens a WebSocket to a server, the messagebus, and sends JSON messages on it. A component sends any topic and subscribes to any topic. This client does not check the content of `data` against a schema.

The server is not part of this package. [ovos-messagebus](https://github.com/OpenVoiceOS/ovos-messagebus) is one server. In tests, `FakeBus` from `ovos-utils` replaces the server and the client ([Testing](testing.md)).

The bus has no authentication. A client that connects to it can send any command and read all traffic. Keep the server on `127.0.0.1`. For remote access, use [HiveMind](https://github.com/JarbasHiveMind). The manual page [Bus Service](https://openvoiceos.github.io/beta-technical-manual/bus-service/) covers the server.

## The message

A message has a topic (`type` on the wire, `msg_type` in Python), a `data` object and a `context` object:

```python
from ovos_bus_client import Message

message = Message(
    "speak",
    {"utterance": "hi", "lang": "en-us"},
    {"source": "demo", "destination": "audio"},
)
```

The `context` object holds routing and state:

- `session`: the state of the conversation ([Sessions](session.md)).
- `source` and `destination`: where the message comes from and where it goes. `reply` swaps them.

`forward`, `reply` and `response` build another message and copy the context. See [Messages](messages.md).

## Topic names

The specifications give topics under `ovos.*`. Many components use the older names, for example `speak` and `recognizer_loop:utterance`. The client bridges the two sets ([Topic names](namespace-migration.md)).

The `<topic>.response` suffix is the default reply topic of `wait_for_response`. The `<topic>.handling` topic is the acknowledgement of the collect protocol ([Waiters and collectors](waiter_and_collector.md)).

## Threads

`MessageBusClient` runs the socket on one thread, started by `run_in_thread()` or `run_forever()`. The default emitter runs each handler in a thread pool. Thus two handlers can run at the same time, and a slow handler does not stop the receive loop.

`run_forever()` runs on the calling thread. It returns after `close()`. After a lost connection it connects again.

`AsyncMessageBusClient` runs on the `asyncio` event loop ([The async client](async_client.md)).

## Specifications

[OVOS-MSG-1](https://github.com/OpenVoiceOS/architecture/blob/dev/msg-1.md) defines the message envelope. `ovos_bus_client.Message` is the class from [ovos-spec-tools](https://github.com/OpenVoiceOS/ovos-spec-tools). [OVOS-SESSION-1](https://github.com/OpenVoiceOS/architecture/blob/dev/session-1.md) defines the wire shape of the session. [OVOS-CONTEXT-1](https://github.com/OpenVoiceOS/architecture/blob/dev/intent-context.md) defines the `intent_context` field.

### Known divergences

The [architecture appendix §5](https://github.com/OpenVoiceOS/architecture/blob/dev/appendix/divergences.md#5-where-the-specs-differ-from-the-reference-implementation) lists the differences between the specifications and the code. These apply to this package:

- `destination` accepts an array. The specification allows one string ([§5.3](https://github.com/OpenVoiceOS/architecture/blob/dev/appendix/divergences.md#53-prescriptive-shape-changes)).
- The `ovos.session.sync` and `ovos.session.update_default` topics are in no specification. They are in the removal scope of the appendix ([removed mechanisms](https://github.com/OpenVoiceOS/architecture/blob/dev/appendix/divergences.md#removed-mechanisms--out-of-band-state-pushes)).
- This package does not correlate replies through `context.utterance_id` (OVOS-PIPELINE-1 §9.1.1).

---
[← Prev](getting_started.md) · [Home](index.md) · [Next →](messages.md)
