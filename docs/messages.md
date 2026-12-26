# Messages

<!-- agent-hint
covers: Message, serialization, forward, reply, response, dig_for_message, CollectionMessage, GUIMessage, encryption helpers
source: ovos_bus_client/message.py; ovos-spec-tools: ovos_spec_tools/message.py
generated: no
verify: python3 docs/check_examples.py
see: concepts.md, waiter_and_collector.md
-->

This page is the reference for the message classes. `Message` is the class of [ovos-spec-tools](https://github.com/OpenVoiceOS/ovos-spec-tools). This package adds the `publish` method and the subclasses on this page.

## Message

```python
Message(msg_type: str, data: dict = None, context: dict = None)
```

`data` and `context` default to `{}`. A `msg_type` that is not a string, or a `data` or `context` that is not a dict, raises `MalformedMessage`.

| Member | Result |
|---|---|
| `serialize()` | The message as JSON text with the keys `type`, `data` and `context` |
| `Message.deserialize(payload)` | A `Message` from JSON text, bytes or a dict |
| `as_dict` | The wire form as a dict. It is a property, not a method |

`serialize()` raises `MalformedMessage` for a topic that is not valid. A valid topic has non-empty segments of ASCII letters, digits, `_` and `-`, joined by `.` or `:`. Two messages are equal when `msg_type`, `data` and `context` are equal.

Serialization does not encrypt. The deprecated encryption is a step of the client ([Configuration](configuration.md#deprecated-encryption-keys)).

## Derivations

| Method | Use |
|---|---|
| `forward(msg_type, data=None)` | Same context, another topic. Use it to relay a message |
| `reply(msg_type, data=None, context=None)` | Adds `context`, then swaps `source` and `destination`. Use it to answer |
| `response(data=None, context=None)` | `reply` on `<topic>.response`, the default topic of `wait_for_response` |
| `publish(msg_type, data, context=None)` | Deprecated. It copies the context without a swap and removes `target` |

```python
def on_query(message):
    answer = message.data["q"].upper()
    bus.emit(message.response({"answer": answer}))
```

`forward` and `reply` also refresh the session. A message that carries the default session gets the default session that this process holds at that moment. A named session that this process bound to the message gives its own state. A `context` argument of `reply` that has a `session` key is kept as given.

## dig_for_message

`dig_for_message(max_records=10)` looks in the calling frames for a `Message` argument, the nearest frame first. It reads the positional and keyword-only arguments of each frame, not the local variables. It returns `None` when it finds nothing.

```python
from ovos_bus_client.message import dig_for_message

def current_topic():
    message = dig_for_message()
    return message.msg_type if message is not None else None
```

Pass the message as an argument when you can.

## CollectionMessage

A handler that `on_collect` registers receives a `CollectionMessage`. It has the attributes `handler_id` and `query_id`. These methods build the reply, and your handler emits it:

| Method | Reply |
|---|---|
| `success(data=None, context=None)` | `<topic>.response` with `succeeded: true`. It adds `query`, `handler` and `succeeded` to `data` |
| `failure()` | `<topic>.response` with `succeeded: false` |
| `extend(timeout)` | `<topic>.handling` with a timeout. See the [limit](waiter_and_collector.md#limits) |

## GUIMessage

`GUIMessage(msg_type, **kwargs)` is the message of the GUI socket. The keyword arguments become `data`. On the wire, the data keys are at the top level, beside `type`. `GUIWebsocketClient` sends it.

## Encryption helpers

`encrypt_as_dict(key, data, nonce=None)` returns a dict with the hex fields `ciphertext`, `tag` and `nonce`. `decrypt_from_dict(key, data)` reverses it. When `tag` is absent, the last 16 bytes of the ciphertext are the tag. Both are in `ovos_bus_client.message`. `serialize` and `deserialize` do not call them.

## Your own topics

- Start each topic with your component name, for example your `skill_id`.
- Name the answer topic `<topic>.response`, so that a caller does not need `reply_type`.
- Keep session state in `context["session"]`, not in `data`.

---
[← Prev](concepts.md) · [Home](index.md) · [Next →](client.md)
