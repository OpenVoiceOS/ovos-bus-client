# Configuration

<!-- agent-hint
covers: the websocket and gui sections, client_from_config, environment flags, async sender, deprecated encryption keys
source: ovos_bus_client/conf.py, ovos_bus_client/client/client.py, ovos_bus_client/session.py
generated: no
verify: python3 docs/check_examples.py
see: client.md, namespace-migration.md
-->

This page lists the keys of the connection with their defaults. It also links the pages that describe the other keys.

## Server address

The client reads the `websocket` section of the OVOS configuration (`ovos-config`):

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

Put it in your `mycroft.conf`, for example `~/.config/mycroft/mycroft.conf`.

| Key | Default | Effect |
|---|---|---|
| `host` | `127.0.0.1` | Server host |
| `port` | `8181` | Server port |
| `route` | `/core` | Path of the WebSocket URL |
| `ssl` | `False` | `true` uses `wss://` |

An argument of the constructor wins over the configuration. The configuration wins over the default. A client with `cache=True` can ignore its address arguments ([The client](client.md#construction)). `load_message_bus_config(**overrides)` returns the four values. It raises `KeyError` when the configuration has no `websocket` section.

Keep `host` on `127.0.0.1`. The bus has no authentication. For remote access, use [HiveMind](https://github.com/JarbasHiveMind).

`MessageBusClient.build_url(host, port, route, ssl)` returns the URL. `ssl` uses the certificates that the system trusts. The client has no argument for other TLS options.

## GUI socket

`GUIWebsocketClient` reads the `gui` section, with `load_gui_message_bus_config`. It does not read the `gui_websocket` section.

| Key | Default | Effect |
|---|---|---|
| `host` | `127.0.0.1` | Server host |
| `port` | `18181` | Server port |
| `route` | `/` | Path of the WebSocket URL |
| `ssl` | `False` | `true` uses `wss://` |

## Read another file

`client_from_config(subconf="core", file_path="/etc/mycroft/bus.conf")` reads a JSON file. Each top-level key holds the arguments of `MessageBusClient`. An address argument (`host`, `port`, `route` or `ssl`) that the file does not give comes from the `websocket` section of the OVOS configuration.

```json
{
  "core": {"route": "/core", "port": 8181}
}
```

```python
from ovos_bus_client import client_from_config

bus = client_from_config()
```

## Bus flags

Each flag has an environment variable and a key in the `websocket` section. The variable wins. The values `1`, `true`, `yes` and `on` mean true.

| Key | Environment variable | Default | Effect |
|---|---|---|---|
| `modernize` | `OVOS_BUS_MODERNIZE` | `True` | Old topic names also reach the `ovos.*` names |
| `emit_legacy` | `OVOS_BUS_EMIT_LEGACY` | `True` | `ovos.*` topics also reach the old names |
| `wire_legacy_twins` | `OVOS_BUS_WIRE_LEGACY_TWINS` | `True` | `emit` of an `ovos.*` topic that has an old name, or of `<skill_id>:stop`, also sends a frame with the old name |
| `async_sender` | `OVOS_BUS_ASYNC_SENDER` | `False` | A queue and one thread write to the socket |

[Topic names](namespace-migration.md) explains the first three flags.

## Async sender

By default `emit` writes to the socket on the calling thread. With `async_sender`, `emit` puts the frame in a queue and one daemon thread writes it. Frames from one thread keep their order.

- The queue holds up to 5000 frames. When it is full, `emit` drops the frame, counts it and logs an error at most once a second.
- `wait_for_response` waits for the queue to empty before it starts its timeout.
- `flush(timeout=5.0)` waits for the queued frames and returns `False` on a timeout.
- `close` waits up to 5 seconds for the queue. Then it closes the socket, and frames that remain are lost.
- A message and its frame with the old name are two entries. When the queue is full, one can be dropped and the other sent.

The async client has no queue.

## Response mode

`skills.converse.response_timeout` is the number of seconds that the response window of a skill stays open. `Session.enable_response_mode()` uses it. The default is `300`. See [Sessions](session.md#response-mode).

## Other keys

| Key | Where it applies |
|---|---|
| `lang`, `site_id`, `location`, `system_unit`, `time_format`, `date_format`, `session.ttl`, `intents.pipeline`, `intents.blacklisted_intents`, `intents.blacklisted_pipelines`, `skills.blacklisted_skills` | [Session defaults](session.md#defaults) |
| `context.timeout` (`2` minutes), `context.greedy` (`False`), `context.keywords` (`[]`), `context.max_frames` (`3`) | The deprecated `Session.context` view and `IntentContextManager` |
| `scheduler.admins` | [Scheduled events](scheduler.md#bus-topics) |
| `gui.disable_gui` | [GUI interface](apis.md#guiinterface) |

## Deprecated encryption keys

`websocket.secret_key` turns on an AES-GCM envelope for each frame. It is deprecated: the client raises a `DeprecationWarning` when it uses the key. `websocket.allow_unencrypted` controls plaintext frames that arrive when a key is set. Its default is `False` with a key and `True` without one. With `False`, a plaintext frame raises `RuntimeError`, and the client reconnects.

Only `MessageBusClient` and `GUIWebsocketClient` use these keys. To stop the encryption, remove `secret_key` or set it to an empty string.

---
[← Prev](async_client.md) · [Home](index.md) · [Next →](session.md)
