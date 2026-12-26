# The client

<!-- agent-hint
covers: MessageBusClient construction, connection, emit, handlers, waits, reconnect, GUIWebsocketClient, send and helper functions
source: ovos_bus_client/client/client.py, ovos_bus_client/client/error_guard.py, ovos_bus_client/send_func.py, ovos_bus_client/util/__init__.py
generated: no
verify: python3 docs/check_examples.py
see: async_client.md, configuration.md, waiter_and_collector.md
-->

This page is the reference for `MessageBusClient`, the threaded client. Import it from `ovos_bus_client`.

## Construction

```python
MessageBusClient(host=None, port=None, route=None, ssl=None,
                 emitter=None, cache=False, session=None)
```

| Argument | Effect |
|---|---|
| `host`, `port`, `route`, `ssl` | The server address. A value that you do not pass comes from the configuration |
| `emitter` | The `pyee` emitter that calls the handlers. The default runs each handler in a thread pool |
| `cache` | `True` reuses the server address of the first client with `cache=True`. The `host`, `port`, `route` and `ssl` arguments of a later client with `cache=True` then have no effect |
| `session` | The [session](session.md) of this client. The default is the default session |

## Connection

| Call | Effect |
|---|---|
| `run_in_thread()` | Starts `run_forever` on a daemon thread and returns the thread |
| `run_forever()` | Runs the socket on this thread until `close()` |
| `close()` | Closes the socket and stops the reconnect loop |

`connected_event` is a `threading.Event`. It is set while the socket is open. The client sends no session message when it connects.

## Emitting

```python
client.emit(Message("speak", {"utterance": "hi"}))
```

When a message has no `context["session"]`, the client adds its own session: the default session of the process, or the named session of the constructor. `emit` can put a second frame on the wire for a topic that has an old name ([Topic names](namespace-migration.md)).

When the socket is not open, `emit` waits for it:

1. It waits up to 10 seconds.
2. A client that never called `run_forever()` or `run_in_thread()` then raises `ValueError`.
3. A client that did waits 10 more seconds. Then it drops the message and logs a warning.

A send error is logged. It is not raised. `flush(timeout=5.0)` waits until the queued frames of the [async sender](configuration.md#async-sender) are written.

## Handlers

| Call | Effect |
|---|---|
| `on(event_name, func)` | Calls `func(message)` for each message of the topic |
| `once(event_name, func)` | Calls the handler one time |
| `remove(event_name, func)` | Removes the handler |
| `remove_all_listeners(event_name)` | Removes all handlers of the topic |

These local events also exist. They are not bus messages:

| Name | When |
|---|---|
| `message` | For each received message, with the JSON string, without the [marked copies](namespace-migration.md) |
| `open` | The socket opened |
| `close` | The socket closed |
| `reconnecting` | The wait after a lost or failed connection is over, and a new attempt starts. The first attempt does not send this event |
| `error` | A connection error that is not a plain network failure, or an exception from a handler |

A handler that you register on both the old and the `ovos.*` name of a topic runs one time for each message. The [stop pair and the pairs whose data is converted](namespace-migration.md#receive-side) are exceptions.

## Waiting for replies

| Call | Result |
|---|---|
| `wait_for_message(message_type, timeout=3.0)` | The next message of the topic, or `None` |
| `wait_for_response(message, reply_type=None, timeout=3.0)` | Sends `message`. The first reply, or `None` |
| `collect_responses(message, min_timeout=0.2, max_timeout=3.0, direct_return_func=...)` | A list with one reply from each handler |
| `on_collect(event_name, func, timeout=2)` | Registers a handler for `collect_responses` |

`reply_type` is a topic or a list of topics. The default is `<topic>.response`. See [Waiters and collectors](waiter_and_collector.md).

## Reconnect

When the connection drops, `run_forever()` waits and connects again. The wait starts at `RECONNECT_INITIAL_S` and doubles after each failed attempt, up to `RECONNECT_MAX_S`. Each wait changes by up to the fraction `RECONNECT_JITTER`. A successful connection resets the wait. A network failure, such as a refused connection, logs a warning for the failure and one for the reconnect. It does not call the `error` handlers.

These class attributes hold the limits:

| Attribute | Value | Meaning |
|---|---|---|
| `RECONNECT_INITIAL_S` | `5.0` | First wait, in seconds |
| `RECONNECT_MAX_S` | `60.0` | Longest wait |
| `RECONNECT_JITTER` | `0.2` | Random part of each wait |
| `CONNECT_WAIT_S` | `10.0` | First wait of `emit` for a connection |
| `SEND_RECONNECT_TIMEOUT_S` | `10.0` | Second wait of `emit` |
| `SENDER_CLOSE_TIMEOUT_S` | `5.0` | Time that `close` gives the async sender |

## Received frames

The client discards a frame that is not valid UTF-8, not a valid message, or has a `session` that is not an object. It logs a warning and keeps the connection. A received message does not change the sessions of the process. The exceptions are the topics that [SessionManager](session.md#bus-updates) subscribes and `ovos.session.update_default`, which this client subscribes.

## GUIWebsocketClient

`GUIWebsocketClient` connects to a GUI socket. It reads the `gui` section ([Configuration](configuration.md#gui-socket)). Its `client_name` argument, default `ovos-gui-client`, and the process id form the `gui_id`. When the socket opens, it sends `mycroft.gui.connected` with that id. It sends `GUIMessage` objects without a session.

## One-shot send

`send` opens a connection, sends one message and closes it. It reads the address from the `websocket` section and adds no session.

```python
from ovos_bus_client import send

send("speak", {"utterance": "hello"})
```

## Helper functions

`ovos_bus_client.util` has these functions. When you call a function that has a `bus` argument and do not give one, it makes a client for itself.

| Function | Effect |
|---|---|
| `get_mycroft_bus(host, port, route, ssl)` | Returns a client that runs on a thread |
| `send_message(message, data, context, bus)` | Sends a message |
| `wait_for_reply(message, reply_type, timeout, bus)` | Sends and returns the reply |
| `listen_for_message(msg_type, handler, bus)` | Calls the handler for each message. It returns the bus |
| `listen_once_for_message(msg_type, handler, bus)` | The same, one time |
| `send_binary_data_message(binary_data, msg_type, msg_data, msg_context, bus)` | Sends bytes as hex in `data["binary"]` |
| `send_binary_file_message(filepath, msg_type, msg_context, bus)` | Sends the content of a file |
| `decode_binary_message(message)` | Returns the bytes |

---
[← Prev](messages.md) · [Home](index.md) · [Next →](async_client.md)
