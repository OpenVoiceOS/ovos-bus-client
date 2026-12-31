# ovos-bus-client documentation

<!-- agent-hint
covers: the pages of the documentation in reading order
source: ovos_bus_client/__init__.py
generated: no
verify: python3 docs/check_examples.py
see: getting_started.md
-->

`ovos-bus-client` connects a Python program to the OpenVoiceOS messagebus. A first program takes four steps: make the client, start it, wait for the connection, emit a message. The [README](../README.md) has the install commands.

| Page | What you get there |
|---|---|
| [Getting started](getting_started.md) | A first program, a reply and a session |
| [Core concepts](concepts.md) | The bus model and the differences from the specifications |
| [Messages](messages.md) | `Message`, its derivations and helpers |
| [The client](client.md) | `MessageBusClient`: connect, handlers, threads, reconnect |
| [The async client](async_client.md) | `AsyncMessageBusClient` for `asyncio` programs |
| [Configuration](configuration.md) | Keys, defaults and environment variables |
| [Sessions](session.md) | `Session` and `SessionManager` |
| [Waiters and collectors](waiter_and_collector.md) | One reply, or one reply from each handler |
| [High-level APIs](apis.md) | GUI, media playback and handler reports |
| [Scheduled events](scheduler.md) | Events at a time or on a period |
| [Command line tools](scripts.md) | The four commands |
| [Patterns](patterns.md) | Short recipes |
| [Testing](testing.md) | Tests without a server |
| [Migration from 1.x](migration.md) | The modules that left this package |
| [Topic names](namespace-migration.md) | The bridge between the old and the `ovos.*` topic names |
| [Development](development.md) | Layout, tests and releases |

Skill and plugin authors read [Getting started](getting_started.md), then [High-level APIs](apis.md). Authors of agent backends read [Sessions](session.md) and [Patterns](patterns.md).
