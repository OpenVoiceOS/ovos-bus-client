# Sessions

<!-- agent-hint
covers: Session, its defaults and mutators, SessionManager, the default and named sessions, bus updates
source: ovos_bus_client/session.py; ovos-spec-tools: ovos_spec_tools/session.py, ovos_spec_tools/context.py
generated: no
verify: python3 docs/check_examples.py
see: messages.md, configuration.md
-->

A session is the state of one conversation: who speaks, the language, the skills that are active and the intent context. It travels in `message.context["session"]`. This page is the reference for `Session` and `SessionManager`.

## Specifications

[OVOS-MSG-1 §4](https://github.com/OpenVoiceOS/architecture/blob/dev/msg-1.md#4-the-session-carrier) says that a session exists in the context and how `forward`, `reply` and `response` copy it. The [OVOS-SESSION-1](https://github.com/OpenVoiceOS/architecture/blob/dev/session-1.md) registry (§3) lists the fields claimed in that version of the specification and names an owner for each one. Another specification can claim more fields (§2.2). Some of the fields are:

- `session_id` and `lang`, defined by SESSION-1 (§3.1, §3.2).
- `pipeline`, owned by OVOS-PIPELINE-1 §5.
- `intent_context`, owned by [OVOS-CONTEXT-1](https://github.com/OpenVoiceOS/architecture/blob/dev/intent-context.md) §2.
- `persona_id`, owned by OVOS-PERSONA-1 §3.
- `site_id`, owned by OVOS-BRIDGE-1 §3.3.

For a field of another specification, SESSION-1 fixes only the name and the wire type. A consumer must carry a key that no specification claims (SESSION-1 §2.3, §2.4).

OVOS-SESSION-2 defines no push topic (§2.7). The client is the authority for a named session (§2.5), and the orchestrator is the authority for the default session (§2.3). The two push topics of this package, `ovos.session.sync` and `ovos.session.update_default`, are in the removal scope of the [architecture appendix](https://github.com/OpenVoiceOS/architecture/blob/dev/appendix/divergences.md#removed-mechanisms--out-of-band-state-pushes).

## Session

`Session` is in `ovos_bus_client.session`. It extends the `Session` of `ovos-spec-tools`.

| Attribute | Content |
|---|---|
| `session_id` | A UUID, or `"default"` for the default session |
| `lang` | BCP-47 language tag |
| `site_id` | Place of the device |
| `location` | `lat`, `lon` and `tz` |
| `pipeline` | Intent pipeline stages, in order |
| `active_handlers` | Skills that ran, newest first |
| `converse_handlers` | Skills that can take the next utterance |
| `response_mode` | The skill that waits for an answer |
| `intent_context` | Context entries of the conversation |
| `blacklisted_skills`, `blacklisted_intents`, `blacklisted_pipelines` | Parts that this session does not use |
| `persona_id` | Persona of this session |
| `system_unit`, `time_format`, `date_format` | Presentation preferences |
| `is_speaking`, `is_recording` | Audio state |

The class also has the transformer lists of OVOS-TRANSFORM-1, `fallback_handlers` and the other language fields of SESSION-1.

### Defaults

`Session()` fills these values when you do not give them. The last column is the value for a key that no configuration file sets. The `mycroft.conf` file inside `ovos-config` sets some of these keys. Without your own configuration, `lang` is `en-US`, `time_format` is `half` and `date_format` is `MDY`. That file also sets `intents.pipeline`, `skills.blacklisted_skills` and `location`.

| Attribute | Source | Value when the key is absent |
|---|---|---|
| `session_id` | A random UUID | |
| `lang` | `lang` | `en-us`, normalized |
| `site_id` | `site_id` | Absent |
| `pipeline` | `intents.pipeline` | A built-in list |
| `blacklisted_skills` | `skills.blacklisted_skills` | `[]` |
| `blacklisted_intents` | `intents.blacklisted_intents` | `[]` |
| `blacklisted_pipelines` | `intents.blacklisted_pipelines` | `[]` |
| `location` | `location` | `{}` |
| `system_unit` | `system_unit` | `metric` |
| `time_format` | `time_format` | `full` |
| `date_format` | `date_format` | `DMY` |
| `expiration_seconds` | `session.ttl` | `-1` |

A session that is built from the session object of a message has the `location` of that object. When the object has no `location` key, the session has none. A `location` of `null` gets the configured one. A carrier with no `session_id` is the default session.

### Read and write the wire form

```python
from ovos_bus_client.session import Session

session = Session(session_id="kitchen", lang="pt-pt")
data = session.serialize()
copy = Session.deserialize(data)
```

`serialize()` returns a dict. It also writes the older keys `active_skills`, `utterance_states` and `context` for older peers. It keeps the unknown keys that the carrier had. A field with a wrong type is dropped with a warning, and the other fields stay.

An empty list is equal to an absent key (OVOS-SESSION-1 §3.4). Both mean that the orchestrator decides. `serialize()` omits an override list that is empty. A deserialized `Session` always has concrete lists, so read its attributes, not the raw dict.

### From a message

`Session.from_message(message)` reads `message.context["session"]`. When that dict has no `lang`, it takes `lang` from the context or the data of the message. Without a session, it returns the default session and logs a warning.

## Change a session

| Method | Effect |
|---|---|
| `add_active_handler(skill_id)` | Puts the skill at the head of `active_handlers` |
| `remove_active_handler(skill_id)` | Removes it |
| `add_converse_handler(skill_id)` | Puts the skill at the head of `converse_handlers` |
| `remove_converse_handler(skill_id)` | Removes it |
| `prune_converse_handlers(ttl)` | Drops the entries older than `ttl` seconds |
| `set_response_mode(skill_id, expires_at)` | Gives the next utterance to the skill |
| `clear_response_mode(skill_id=None)` | Ends the response mode |
| `set_intent_context(key, value=None, *, scope="private", owner_id=None)` | Sets a context entry |
| `remove_intent_context(key, *, scope="private", owner_id=None)` | Removes a context entry |
| `clear_intent_context()` | Removes all context entries |

`active_skills`, `utterance_states` and `context` are deprecated views of `active_handlers`, `response_mode` and `intent_context`. A read of them logs a deprecation warning.

### Response mode

`enable_response_mode(skill_id)` opens the response window for `skills.converse.response_timeout` seconds (default 300). `disable_response_mode(skill_id)` closes it.

### Intent context

A private entry has the key `<owner_id>:<key>`, so the private scope needs `owner_id`. Without it, `set_intent_context` raises `ValueError`. The `shared` scope uses the bare key. The optional `expires_at` and `turns_remaining` arguments end an entry.

A removal does not delete the key. It sets the entry to `null`. OVOS-CONTEXT-1 §5.3 merges `intent_context` entry by entry into the default-session store of the orchestrator. A `null` entry removes the key, and an absent key means "unchanged". A popped key would be absent, and the orchestrator would keep the entry alive. So test an entry with `ovos_spec_tools.context.is_live`, not with a key test.

## SessionManager

`SessionManager` is the class of `ovos-spec-tools` with the bus methods of this package. It is one object for the whole process. It holds the default session only. A named session belongs to its client and travels on each message.

| Method | Effect |
|---|---|
| `get(message=None)` | The session of a message. Without one, it looks in the calling frames, then returns the default session |
| `get_default_session()` | The default session |
| `update(sess)` | Stores the state of a default session. A named session is returned and not stored |
| `reset_default_session()` | Replaces the default session and broadcasts it |
| `fold_inbound(message)` | For the orchestrator: merges an inbound default session into the store |
| `held_session(session_id)` | The object that this process holds for an id |

For a named session, `get(message)` builds the session from the message. A second call on the same message returns the same object. Each mutator calls `update`. So a change to the default session changes the store, and a change to a named session changes only that object. Keep the object, or send it back with the next message.

```python
from ovos_bus_client.session import SessionManager

def handle(message):
    session = SessionManager.get(message)
    session.lang = "pt-pt"
    SessionManager.update(session)
    bus.emit(message.reply("my.skill.done", context={"session": session.serialize()}))
```

### Bus updates

`SessionManager.connect_to_bus(bus)` subscribes these topics and sends nothing:

| Topic | Effect |
|---|---|
| `recognizer_loop:record_begin`, `recognizer_loop:record_end` | Set `is_recording` |
| `recognizer_loop:audio_output_start`, `recognizer_loop:audio_output_end` | Set `is_speaking` |
| `ovos.session.sync` | Merges a default session into the store, or the context of a held named session |

A `ovos.session.sync` message with no session asks for the default session. The reply is `ovos.session.update_default`, which each client applies.

After `connect_to_bus`, `is_speaking(session)` and `is_recording(session)` read the flags. `wait_while_speaking(timeout=15, session=None)` and `wait_while_recording(timeout=45, session=None)` block until the matching end topic.

## Limits

- A client of the stable release 1.5.0 overwrites the default session of the orchestrator when it connects ([#500](https://github.com/OpenVoiceOS/ovos-bus-client/issues/500)).
- The default-session broadcast can overwrite a newer change ([#504](https://github.com/OpenVoiceOS/ovos-bus-client/issues/504)).

## Agent backends

A backend that serves many users keeps one session for each user. Put `session.serialize()` in the context of the request. Read the session of the reply with `Session.from_message(reply)` and store it for the next turn.

---
[← Prev](configuration.md) · [Home](index.md) · [Next →](waiter_and_collector.md)
