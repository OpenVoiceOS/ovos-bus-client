# Topic names

<!-- agent-hint
covers: the two names of a migrated topic, the intent topic suffix, the modernize, emit_legacy and wire_legacy_twins flags, deduplication
source: ovos_bus_client/client/client.py; ovos-spec-tools: ovos_spec_tools/messages.py, ovos_spec_tools/intent_topics.py
generated: no
verify: python3 docs/check_examples.py
see: configuration.md, messages.md
-->

Some bus topics have two names: an old name and an `ovos.*` name from the OVOS specifications. The client bridges them, so a program that uses one name works with a program that uses the other.

The list of pairs is `MIGRATION_MAP` in [`ovos_spec_tools/messages.py`](https://github.com/OpenVoiceOS/ovos-spec-tools/blob/dev/ovos_spec_tools/messages.py). A message on `<skill_id>:stop` also reaches `<skill_id>.stop`. The other direction is not bridged.

## Send side

`emit` of an `ovos.*` topic that has an old name, or of `<skill_id>:stop`, sends two frames: the message, then a copy with the old name. The copy has `_namespace_compat_twin` in its context. It is for a receiver that does not bridge. `emit` of an old name sends one frame.

The second frame needs both `emit_legacy` and `wire_legacy_twins`.

## Receive side

A received message goes to the handlers of its topic. It also goes, inside the process only, to the handlers of the other name. `modernize` sends an old name to the `ovos.*` handlers. `emit_legacy` sends an `ovos.*` name to the old handlers. Where the two shapes differ, the data is converted. For example, `detach_intent` and `ovos.intent.deregister` have different fields.

A marked copy is not delivered a second time. The client trusts the mark only when it saw the matching message in the last 5 seconds. So a reply that inherits the context of a copy is still delivered.

A handler that subscribes to both names of a pair runs one time. There are two exceptions. When the conversion changes the data, as for `detach_intent` and `ovos.intent.deregister`, the handler runs two times, one time with each shape. The stop pair is the other exception. A handler on `<skill_id>:stop` and `<skill_id>.stop` runs two times for one `<skill_id>:stop` message.

## Intent topics

An intent dispatch has the topic `<skill_id>:<intent_name>`. Older skills listen on `<skill_id>:<intent_name>.intent`.

- `emit` of a topic with no suffix also sends a copy with the suffix, marked `_intent_compat_twin`. `emit_legacy` controls this.
- A received topic with the suffix, and no mark, also goes to the handlers of the name without the suffix. `modernize` controls this.

A topic with a colon is not always an intent. `is_intent_topic` in `ovos_spec_tools.intent_topics` decides.

## Flags

| Flag | Default | Turn it off |
|---|---|---|
| `modernize` | `True` | When each sender on the bus uses `ovos.*` names |
| `emit_legacy` | `True` | When no receiver on the bus needs old names |
| `wire_legacy_twins` | `True` | When each receiver on the bus bridges, so the second frame is not necessary |

[Configuration](configuration.md#bus-flags) gives the keys and the environment variables. The flags apply to one process.

## Mixed versions

- A client of the stable release 1.5.0 does not bridge. It needs the frame with the old name.
- A client that bridges but does not know the mark handles the event two times. Upgrade it.

## Limits

- The guard of an intent pair is shared by all handlers on either name. Take a client where handler A listens on one name and an unrelated handler B on the other. When one message has A's frame and B's frame, B does not run. To watch all traffic, subscribe to `message`.
- Two equal messages on the two names of a pair, less than 1 second apart, count as one.

---
[← Prev](migration.md) · [Home](index.md) · [Next →](development.md)
