# Migration from 1.x

<!-- agent-hint
covers: the modules that 2.x removes, their replacements, deprecated names, changed behaviour
source: pyproject.toml, ovos_bus_client/__init__.py, ovos_bus_client/apis/enclosure.py, ovos_bus_client/message.py
generated: no
verify: python3 docs/check_examples.py
see: messages.md, namespace-migration.md
-->

This page lists what a program that uses `ovos-bus-client` 1.x must change for 2.x. The package registers command line scripts only. It registers no plugin entry points.

## HiveMind agent protocol

`ovos_bus_client.hpm` is removed. Install [hivemind-ovos-agent-plugin](https://github.com/JarbasHiveMind/hivemind-ovos-agent-plugin):

```bash
uv pip install --prerelease=allow hivemind-ovos-agent-plugin
```

The stable release 0.1.0 needs `ovos-bus-client` 1.x, so use a prerelease.

```python
from hivemind_ovos_agent_plugin import OVOSProtocol
```

## Message bus solver

`ovos_bus_client.opm` and its `neon.plugin.solver` entry point are removed. [ovos-messagebus-chat-plugin](https://github.com/OpenVoiceOS/ovos-messagebus-chat-plugin) provides a chat engine in the `opm.agents.chat` group, under the name `ovos-messagebus`. It is not a solver, so change the configuration that names the old solver. PyPI has prereleases of it only:

```bash
uv pip install --prerelease=allow ovos-messagebus-chat-plugin
```

## Deprecated names

| Name | Use |
|---|---|
| `Message.publish` | `Message.forward` or `Message.reply` |
| `ovos_bus_client.apis.enclosure.EnclosureAPI` | `ovos_gui_api_client.EnclosureAPI` |
| `schedule_event` and the other deprecated scheduler methods | [`schedule`](scheduler.md) |
| `ClassicAudioServiceInterface` | `OCPInterface` |
| `Session.context`, `active_skills`, `utterance_states` | `intent_context`, `active_handlers`, `response_mode` |
| `websocket.secret_key` | No replacement. See [Deprecated encryption keys](configuration.md#deprecated-encryption-keys) |

## Changed behaviour

- `Message.serialize` and `Message.deserialize` handle plain JSON. The deprecated encryption is in the client, at the socket ([OVOS-MSG-1 §1](https://github.com/OpenVoiceOS/architecture/blob/dev/msg-1.md#1-scope) excludes encryption from the message).
- `SessionManager` holds the default session only. See [Sessions](session.md#sessionmanager).
- The client bridges the [two names](namespace-migration.md) of a topic.

A client of the stable release 1.5.0 sends `ovos.session.sync` when it connects. It overwrites the default session of an orchestrator that runs this package from 2.11.13a1 ([#500](https://github.com/OpenVoiceOS/ovos-bus-client/issues/500)). Upgrade each client on the bus.

---
[← Prev](testing.md) · [Home](index.md) · [Next →](namespace-migration.md)
