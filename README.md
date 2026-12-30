# OpenVoiceOS Bus Client

<!-- agent-hint
covers: what the package is, how to install it, one example, the command line tools and the list of pages
source: pyproject.toml, ovos_bus_client/__init__.py, ovos_bus_client/conf.py, ovos_bus_client/scripts.py
generated: no
verify: python3 docs/check_examples.py
see: docs/index.md
-->

`ovos-bus-client` is the Python client for the OpenVoiceOS messagebus. The messagebus is the WebSocket server that OVOS components use to talk to each other. With this library a program sends messages, receives them, waits for replies and keeps the session of each conversation.

> **The bus has no authentication.** A client that connects to it can send any command and can read the traffic of all other clients. Keep the server on `127.0.0.1`. Do not expose the port on a network. For remote access, use [HiveMind](https://github.com/JarbasHiveMind).

## Install

```bash
uv pip install --prerelease=allow ovos-bus-client
```

The `--prerelease=allow` flag is necessary because these pages describe the prerelease versions. The stable release 1.5.0 does not have the async client or the scheduler protocol.

The async client needs the `async` extra:

```bash
uv pip install --prerelease=allow "ovos-bus-client[async]"
```

## Quick start

Send one message:

```python
from ovos_bus_client import MessageBusClient, Message

client = MessageBusClient()
client.run_in_thread()
client.connected_event.wait()

client.emit(Message("speak", {"utterance": "Hello World"}))
client.close()
```

Receive messages until you stop the program:

```python
from ovos_bus_client import MessageBusClient

client = MessageBusClient()

def on_speak(message):
    print("OVOS said:", message.data.get("utterance"))

client.on("speak", on_speak)
client.run_forever()
```

The same work with `asyncio`:

```python
import asyncio

from ovos_bus_client import AsyncMessageBusClient, Message

async def main():
    bus = AsyncMessageBusClient()
    await bus.connect()
    await bus.emit(Message("speak", {"utterance": "hello from asyncio"}))
    await bus.close()

asyncio.run(main())
```

## Command line tools

| Command | What it does |
|---|---|
| `ovos-speak {utterance} [lang]` | Emits `speak`, so that OVOS says the text |
| `ovos-say-to {utterance} [lang]` | Emits `recognizer_loop:utterance` with the text |
| `ovos-ask {utterance} [lang]` | Sends an utterance, prints the answers and can check them |
| `ovos-wait-for {type}` | Waits for a message |
| `ovos-bus {emit, listen}` | Sends a message, or prints the messages on the bus |
| `ovos-listen` | Emits `mycroft.mic.listen` |
| `ovos-stop` | Stops what the assistant is doing |
| `ovos-status [service ...]` | Tells if the services are ready |
| `ovos-simple-cli [lang]` | Sends each line that you type as an utterance |

## Configuration

The client reads the `websocket` section of the OVOS configuration (`ovos-config`). The default address is `ws://127.0.0.1:8181/core`. You can set the address in the constructor:

```python
from ovos_bus_client import MessageBusClient

client = MessageBusClient(host="127.0.0.1", port=8181)
```

## Documentation

The [docs index](docs/index.md) lists the pages in reading order.

| Page | What you get there |
|---|---|
| [Getting started](docs/getting_started.md) | A first program, a reply and a session |
| [Core concepts](docs/concepts.md) | The bus model and the differences from the specifications |
| [Messages](docs/messages.md) | `Message`, its derivations and helpers |
| [The client](docs/client.md) | `MessageBusClient`: connect, handlers, threads, reconnect |
| [The async client](docs/async_client.md) | `AsyncMessageBusClient` for `asyncio` programs |
| [Configuration](docs/configuration.md) | Keys, defaults and environment variables |
| [Sessions](docs/session.md) | `Session` and `SessionManager` |
| [Waiters and collectors](docs/waiter_and_collector.md) | One reply, or one reply from each handler |
| [High-level APIs](docs/apis.md) | GUI, media playback and handler reports |
| [Scheduled events](docs/scheduler.md) | Events at a time or on a period |
| [Command line tools](docs/scripts.md) | The four commands |
| [Patterns](docs/patterns.md) | Short recipes |
| [Testing](docs/testing.md) | Tests without a server |
| [Migration from 1.x](docs/migration.md) | The modules that left this package |
| [Topic names](docs/namespace-migration.md) | The bridge between the old and the `ovos.*` topic names |
| [Development](docs/development.md) | Layout, tests and releases |
| [OVOS technical manual: Bus Service](https://openvoiceos.github.io/beta-technical-manual/bus-service/) | The messagebus in the whole system |

## Related

- [OVOS Architecture](https://github.com/OpenVoiceOS/architecture): the specifications of OVOS. The Bus Message Specification ([OVOS-MSG-1](https://github.com/OpenVoiceOS/architecture/blob/dev/msg-1.md)) defines the message envelope that this client uses. See [Known divergences](docs/concepts.md#known-divergences) for the differences.
- [ovos-spec-tools](https://github.com/OpenVoiceOS/ovos-spec-tools): the Python implementation of the specifications. `ovos_bus_client.Message` is `ovos_spec_tools.message.Message`.
- [ovos-pydantic-models](https://github.com/OpenVoiceOS/ovos-pydantic-models): Pydantic models of OVOS bus messages ([browse them](https://openvoiceos.github.io/ovos-pydantic-models/)).
- [HiveMind](https://github.com/JarbasHiveMind): remote access to an OVOS system.

## License

Apache 2.0. See [LICENSE](LICENSE).
