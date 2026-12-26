# The async client

<!-- agent-hint
covers: AsyncMessageBusClient, its connection, emit, handlers, waits, collect, and the differences from MessageBusClient
source: ovos_bus_client/client/async_client.py, ovos_bus_client/client/error_guard.py
generated: no
verify: python3 docs/check_examples.py
see: client.md, waiter_and_collector.md
-->

`AsyncMessageBusClient` is the client for `asyncio` programs. It reads and writes the socket on the event loop, with the [`websockets`](https://websockets.readthedocs.io/) library.

## Install

`websockets` comes with the `async` extra:

```bash
uv pip install --prerelease=allow "ovos-bus-client[async]"
```

Without `websockets`, the rest of the package works. `connect()` then raises `ImportError`.

## Quick start

```python
import asyncio

from ovos_bus_client import AsyncMessageBusClient, Message

async def main():
    bus = AsyncMessageBusClient()
    await bus.connect()

    bus.on("speak", lambda message: print(message.data.get("utterance")))
    await bus.emit(Message("speak", {"utterance": "Hello world"}))

    reply = await bus.wait_for_response(Message("my.skill.question"), timeout=5.0)
    if reply is not None:
        print(reply.data)

    await bus.close()

asyncio.run(main())
```

## Construction and connection

```python
AsyncMessageBusClient(host=None, port=None, route=None, ssl=None,
                      cache=False, session=None)
```

The arguments have the same meaning as in [The client](client.md#construction). The client has no `emitter` argument.

| Call | Effect |
|---|---|
| `await connect(retry=True, retry_delay=5.0)` | Opens the socket and starts the receive task |
| `await close()` | Closes the socket and cancels the receive task |

With `retry=True`, `connect()` tries again every `retry_delay` seconds while the connection fails with `OSError`. With `retry=False`, it raises. `connected` is `True` while the socket is open. The client sends no session message when it connects.

The async client does not reconnect. When the socket closes, it calls the `close` handlers. Call `await bus.connect()` again from your program.

## Emit

```python
await bus.emit(Message("speak", {"utterance": "Hello"}))
```

A message with no `context["session"]` gets the session of the client. The client sends the same frames as `MessageBusClient`, the [old topic names](namespace-migration.md) included. `emit` waits up to 10 seconds for a connection, then raises `ValueError`. A send error is logged.

## Handlers

`on`, `once`, `remove` and `remove_all_listeners` are normal calls, not coroutines. A handler is a function or a coroutine function.

These local events also exist: `open`, `close`, `message` (the JSON string of a received frame, without the [marked copies](namespace-migration.md)) and `error`.

An exception from a handler goes to the `error` event. A built-in listener logs it with its traceback. Your `bus.on("error", handler)` also receives it. Do not remove every `error` listener. Without one, an exception from a handler that is a plain function stops the receive task.

## Waits

| Call | Result |
|---|---|
| `await wait_for_message(message_type, timeout=3.0)` | The next message of the topic, or `None` |
| `await wait_for_response(message, reply_type=None, timeout=3.0)` | Sends `message`. The first reply, or `None` |
| `await collect_responses(message, min_timeout=0.2, max_timeout=3.0, direct_return_func=None)` | A list with one reply from each handler |

`AsyncMessageWaiter` and `AsyncMessageCollector` are in `ovos_bus_client.client.async_client`. `wait_for_message` and `wait_for_response` use the waiter. `collect_responses` uses the collector.

```python
from ovos_bus_client.client.async_client import AsyncMessageWaiter

waiter = AsyncMessageWaiter(bus, ["type.a", "type.b"])
message = await waiter.wait(timeout=5.0)
```

## Collect replies

```python
responses = await bus.collect_responses(
    Message("my.skill.question", {"q": "who is Socrates"}),
    min_timeout=0.2,
    max_timeout=3.0,
    direct_return_func=lambda message: message.data.get("conf", 0) > 0.9,
)
```

The collector waits `min_timeout` for handlers to register. With no handler, it returns `[]`. Otherwise it waits until each handler has answered, or `max_timeout` has passed. The check counts only the handlers that have registered at the time of a reply. So the list can miss a handler that registers after another one answers. The collector does not use the timeout that a handler announces.

The async client has no `on_collect`. A handler registers with `bus.on` and sends the two messages of the [protocol](waiter_and_collector.md#protocol) itself.

## Differences from MessageBusClient

| Feature | `MessageBusClient` | `AsyncMessageBusClient` |
|---|---|---|
| Library | `websocket-client` | `websockets` |
| `emit` | A normal call | A coroutine |
| Start | `run_forever` or `run_in_thread` | `await connect()` |
| Reconnect | Automatic | Call `connect()` again |
| `on_collect` | Yes | No |
| GUI subclass | `GUIWebsocketClient` | None |
| Deprecated encryption | Yes | No |

---
[← Prev](client.md) · [Home](index.md) · [Next →](configuration.md)
