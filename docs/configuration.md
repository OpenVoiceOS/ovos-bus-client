# Configuration

`ovos-bus-client` reads its connection settings from the standard OVOS
configuration via `ovos-config`. You rarely set anything explicitly.

## Security: do not change `host` away from localhost

The default `host` is `127.0.0.1` on purpose. The bus has no auth, no
authorisation, and no scopes; any client that can open the socket can issue
any natural-language command or take over any subsystem. Bind to localhost
only, and treat the bus as private to the device.

For remote access, run [HiveMind](https://github.com/JarbasHiveMind) in front
of the bus — it terminates external connections, authenticates by `api_key`,
and enforces ACLs / policies before any message reaches the bus.

See [Core concepts → The bus is OVOS's nervous system](concepts.md#the-bus-is-ovoss-nervous-system--and-it-is-private).

## Default config block

```json
{
  "websocket": {
    "host": "127.0.0.1",
    "port": 8181,
    "route": "/core",
    "ssl": false
  }
}
```

Save it under `~/.config/mycroft/mycroft.conf` (or any of the standard
`ovos-config` search paths) to override the built-in defaults.

## How it is loaded

`load_message_bus_config(**overrides)` — `ovos_bus_client/conf.py:18` —
returns a `MessageBusConfig` namedtuple `(host, port, route, ssl)`.

Resolution order, highest priority first:

1. Keyword arguments passed to `load_message_bus_config`.
2. The `websocket` section of the loaded `ovos-config` configuration.
3. Hardcoded defaults (`127.0.0.1`, `8181`, `/core`, `False`).

`MessageBusClient.__init__` calls this with whatever was passed to its own
constructor, so `MessageBusClient(host="some.host")` does the right thing
without you ever touching `conf.py`.

## GUI bus config

The GUI bus uses a separate block read by `load_gui_message_bus_config`
(`conf.py:52`). Same shape, different defaults — see the source if you need
the exact values.

## `client_from_config(subconf="websocket", **overrides)`

`ovos_bus_client/conf.py` also exposes `client_from_config` — a helper that
loads config and constructs a `MessageBusClient` in one step. Use it when you
want a non-default subconfiguration block, e.g. a secondary bus on a
different port.

```python
from ovos_bus_client import client_from_config

bus = client_from_config()                       # standard "websocket" block
gui = client_from_config("gui_websocket")        # custom block
```

## Connection knobs

| Argument | Default | Effect |
|---|---|---|
| `host`   | `127.0.0.1` | WebSocket host. |
| `port`   | `8181`      | WebSocket port. |
| `route`  | `/core`     | HTTP path component of the WebSocket URL. |
| `ssl`    | `False`     | If `True`, use `wss://` rather than `ws://`. |

The full URL is built by `MessageBusClient.build_url(host, port, route, ssl)`
(`ovos_bus_client/client/client.py:67`) — call it directly if you need the
URL string for logging or non-WebSocket tooling.

## Response-mode time limit

`skills.converse.response_timeout` is the number of seconds that the response
window of a skill stays open. `Session.enable_response_mode()` sets the window
to end this many seconds from now. After that time, the next utterance is
matched normally. The default is `300`. The
key is in the same `skills.converse` block as `timeout`.

## TLS / wss

Set `"ssl": true` in `mycroft.conf` (or pass `ssl=True`). The underlying
`websocket-client` library handles certificate validation against the system
trust store. If you are running a self-signed server, you will need to either
trust the cert at the OS level or fork the client — the `MessageBusClient`
itself does not expose an `sslopt` argument.

## When config is wrong

If `mycroft.conf` exists but has no `websocket` section,
`load_message_bus_config` raises `KeyError` (`conf.py:33`). To tolerate
missing config, either:

- Catch the exception and fall back to defaults yourself, or
- Construct `MessageBusClient(host="127.0.0.1", port=8181, route="/core",
  ssl=False)` explicitly so the loader is never consulted.

## Deprecated: `websocket.secret_key` and `websocket.allow_unencrypted`

These two keys activate a legacy AES-GCM envelope encryption scheme applied at
the WebSocket transport edge. The scheme is **deprecated** — a
`DeprecationWarning` fires every time encryption or decryption engages, and the
wrapper will be removed in a future major release.

| Key | Type | Behaviour |
|---|---|---|
| `websocket.secret_key` | `str` | AES-GCM key. An empty string and an absent key are both treated as falsy — encryption is disabled in either case. |
| `websocket.allow_unencrypted` | `bool` | When a key is set, controls whether plaintext inbound frames are accepted (`True`) or rejected with `RuntimeError` (`False`). Defaults to `False` when a key is configured, `True` when no key is configured. |

To opt out, remove `secret_key` from the `websocket` block (or set it to an
empty string). For remote-access security, use
[HiveMind](https://github.com/JarbasHiveMind), which provides proper
authentication and encryption at a higher layer.

See [The client → Deprecated transport-edge encryption](client.md#deprecated-transport-edge-encryption)
for implementation details.

## `websocket.async_sender`: optional single-writer outbound queue

By default every call to `emit()` serializes its message and writes it to the
WebSocket on the calling thread. The client holds its own lock around each
socket write, so frames from concurrent emitters never interleave, whatever
the version of websocket-client. Setting `websocket.async_sender` (or the
environment variable `OVOS_BUS_ASYNC_SENDER`) to a truthy value changes this:
`emit()` serializes the message and hands it to a bounded queue, and a single
daemon thread owns the socket and writes queued frames one at a time. Ordering
is preserved per emitting thread, since each thread's frames land on the queue
in the order it produced them and the single writer drains it strictly FIFO.
The flag is off by default.

`wait_for_response()` flushes the queue before it starts waiting for the
reply, so the response timeout still covers the time the request itself
spends waiting to reach the socket rather than starting to count down before
the frame has even left the process.

The queue holds up to 5000 frames. Once it is full, `emit()` drops the new
frame immediately instead of blocking the caller, increments a per-client
drop counter, and logs an error at most once per second naming the message
type and the cumulative count, so an operator under sustained overflow gets
one line a second rather than a flood. `close()` waits for the queue to drain
before closing the socket, up to a bounded timeout. If the sender has not
finished by then, the socket closes anyway and any frames still queued are
lost. Under overflow, a message and its legacy namespace or intent twin (see
[the namespace migration docs](namespace-migration.md)) are two separate
frames on the same queue, so one can be written while the other is dropped.

## Environment variables

`ovos-bus-client` reads environment variables for a handful of transport
flags, `OVOS_BUS_ASYNC_SENDER` among them — see the section above and
[the namespace migration docs](namespace-migration.md) for the others.
Everything else in `mycroft.conf` is read by `ovos-config`; see its own
documentation for env-based overrides of arbitrary config values.
