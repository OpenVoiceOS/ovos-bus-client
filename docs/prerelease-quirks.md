# Prerelease quirks

This file lists everything that changed or broke since the last stable
release, `1.5.0`. It is version-stamped and newest first. If you install an
alpha of `ovos-bus-client`, read this before you file a bug: the behavior
you are seeing may be documented here already.

This file resets at the next stable release. At that point its contents
become upgrade notes for the `1.5.0 -> next-stable` jump, and a new, empty
quirks log starts.

## 2.12.7a4

`OCPQuery` does not ask for the GUI status, so a search on a device with no
GUI service starts at once and not after 3 seconds. The attribute `has_gui`
is gone. The end of a search does not end a later search of the same
`OCPQuery`.

## 2.11.29a2

`MessageBusClient` reconnects after the server closes the connection with a
close frame. With `websocket-client` older than 1.9.1 the receive thread
ended instead and the client stayed offline until the process restarted.
`bus.close()` is the one call that stops the reconnect loop.

## 2.11.29a1

`MessageBusClient.remove_all_listeners(event_name)` releases the dedup
bookkeeping of the listeners it removes, as `remove()` does. Before, the
handler registrations, the per-handler mirror guard and the intent-pair
guard stayed in memory after the call. No guard outlives
the last listener of its topic pair.

## 2.11.26a2

A namespace counterpart carries the sender's session verbatim. This includes
the `lang` and `active_skills` of a `default` session. Before, the receiving
process re-stamped its own default session onto the counterpart, so a handler
bound to both spellings of a topic ran twice and saw a different `lang` on
each.

## 2.11.27a2

`AsyncMessageBusClient.on()` and `once()` run a handler bound to both
spellings of a migrated topic once per emit, as `MessageBusClient` does. A
handler on both `recognizer_loop:utterance` and `ovos.utterance.handle` no
longer runs twice for one utterance. `remove()` and `remove_all_listeners()`
release the guards. A handler on a shape-changing pair such as
`detach_intent` and `ovos.intent.deregister` still runs twice, in both
clients, because the two frames carry different payloads.

The async client also has the intent-topic pair guard of the sync client. One
guard covers an intent topic and its `.intent` spelling, so it works for
handlers bound through separate closures. The trade-off is the same as in the
sync client: if unrelated handler A listens on the canonical spelling and
unrelated handler B listens on the suffixed spelling of one async client, the
dispatch reaches only one of them. Listen on `message`, or use a second
client, to observe the other spelling.

## 2.11.16a1

`MessageBusClient` reconnects from `run_forever()`'s loop instead of
recursing into a new `run_forever()` from inside `on_error()`. The old shape
nested every reconnect attempt inside the stack frame of the failed one, so
on a bus that stayed away for a while (a messagebus pod being recreated) each
failed attempt added a few frames that never unwound while the bus stayed
up, every logged traceback repeated every earlier failure, and after enough
attempts the receive thread hit the recursion limit and died silently: the
client never reconnected again. Observable differences: the stack depth in
callbacks is constant across reconnects, `close()` interrupts a reconnect
wait immediately, a `close` event is delivered on every disconnect (before
`reconnecting`), and `on_error()` returns without sleeping.

Socket-level failures (`EPERM`, `EACCES`, `EHOSTUNREACH`, `ENETUNREACH`,
`ENETDOWN`, `EHOSTDOWN`, `ETIMEDOUT`, `EPIPE`, `ENOTCONN`, `EBADF`,
`ECONNABORTED`, `EADDRNOTAVAIL`, DNS and websocket timeouts) are now handled
like `ECONNREFUSED`/`ECONNRESET`: one warning line, no traceback, no `error`
event. A listener on `error` that relied on receiving `PermissionError` or
`OSError` from a failed connect will no longer see it.

The reconnect backoff carries a random +/-20 % jitter and its bounds are
class attributes (`RECONNECT_INITIAL_S`, `RECONNECT_MAX_S`,
`RECONNECT_JITTER`); the defaults keep the 5 s -> 60 s ramp.

## 2.11.13a4

`websocket.async_sender` (env `OVOS_BUS_ASYNC_SENDER`) is a new, off-by-default
flag that moves outbound writes onto a single dedicated thread instead of the
calling thread — see [the configuration docs](configuration.md#websocketasync_sender-optional-single-writer-outbound-queue)
for what it changes. The trade-off worth knowing before turning it on: under
sustained overflow, a message and its legacy twin (the compatibility frame
sent alongside a migrated namespace or intent topic) are two separate frames
on the same bounded queue, so one can be written while the other is silently
dropped. A consumer that only understands the legacy topic can therefore miss
a frame that a canonical-topic consumer received. Leave the flag off on any
deployment that still depends on legacy topics under sustained load.

The realistic production path into the overflow drop is a broker restart, because the client's reconnect backoff progressively waits 5, 10, 20, 40, and then 60 seconds (capped) between reconnection attempts. During this period, frames emitted with the queue on accumulate up to the 5000-frame limit and are then dropped and counted. With the queue off, those same periods block callers instead.

## 2.11.13a1 - 2.11.13a2

`SessionManager` owns the pre-spec session shims outright instead of
borrowing them from `ovos-spec-tools`: `ovos.session.sync` and
`ovos.session.update_default` are the client's own `LEGACY_SESSION_SYNC` and
`LEGACY_SESSION_UPDATE_DEFAULT` string constants, and the default-session
mirror is written by the client's own `get_default_session` /
`reset_default_session` overrides rather than by reaching into the registry's
`_store`. SESSION-2 §2.7 defines no push topic for session sync, so neither
constant is a `SpecMessage` member.

Pin `ovos-bus-client` and `ovos-spec-tools` from the same alpha channel.
`ovos-spec-tools` drops its private `_store` classmethod in `1.10.1a1` and
`SpecMessage.SESSION_SYNC` in `1.11.0a2`. `ovos-bus-client` `2.7.0a1` through
`2.11.0a1` call `cls._store(...)` directly (fixed in `2.11.1a1`, #313), and
`2.7.0a1` through `2.11.9a1` reference `SpecMessage.SESSION_SYNC` (replaced by
the local `LEGACY_SESSION_SYNC` constant in `2.11.10a1`, #336). None of those
client releases cap `ovos-spec-tools`'s upper bound, so an install that
upgrades only `ovos-spec-tools` past `1.10.0a1` while `ovos-bus-client` stays
below `2.11.1a1` goes deaf on named sessions: an inbound session-sync frame
raises `AttributeError: _store` before local dispatch. The supported pairing
is `ovos-bus-client>=2.11.10a1` with `ovos-spec-tools>=1.11.0a2`; a partial
upgrade of only one package is not a supported combination.

## 2.11.0a1

The event scheduler was rewritten against SCHEDULER-1 and now speaks an
`ovos.scheduler.*` request/response protocol alongside the
`mycroft.scheduler.*` topics, which keep working for one stable cycle and log
a deprecation notice naming the release that drops them. `EventScheduler` is
the new service under its old name, so nothing that starts it needs to
change.

Four behaviour changes are worth knowing about before you upgrade. The store
moved from the XDG configuration directory to the XDG state directory, where
it belongs; an existing `schedule.json` is copied there on first start and the
original left in place. Recurring schedules now survive a restart instead of
being deleted on shutdown. A one-shot that was due while the service was down
now fires late within its grace period, or is reported on
`ovos.scheduler.missed`, rather than being dropped silently. And scheduling
the same name twice replaces rather than appends, so a skill that re-creates
its schedules on boot no longer doubles them.

The client derives a schedule's id from the event name alone when you do not
pass one, so a component keeps one schedule per event and re-scheduling
replaces it. Give explicit ids when one event needs several schedules. The
client also owns the handler it registers: cancelling a schedule removes it,
and replacing a schedule replaces it.

Two smaller changes can surface as a behaviour difference. A fired event
carries the context of the request that created the schedule, unchanged, plus
a `context["scheduler"]` block describing the occurrence — on both protocols,
including the session, which is what the scheduler this replaced did. A
request made with no context still fires with none. And
`mycroft.scheduler.get_event` answers with
`{"event": ..., "schedule": [...]}` instead of a bare list, because the
message spec refuses a list-shaped payload and the old reply could not be
constructed at all.

## 2.10.0a2

A clean `close()` could still surface `RuntimeError: cannot schedule new
futures after interpreter shutdown` from the default `ExecutorEventEmitter`
(a `pyee` emitter backed by a bare `ThreadPoolExecutor`, whose `emit()`
submits to it). The receiver thread `run_in_thread()` starts is a daemon, so
it can still be mid-emit -- inside `on_error()`'s reconnect backoff -- when
the interpreter starts tearing down, and by then the executor refuses new
work with that `RuntimeError` instead of a clean no-op. `close()` now joins
the thread `run_in_thread()` started (2 second timeout) and, as its very
last step, shuts the emitter down (`self.emitter.shutdown(wait=False)`,
skipped for emitters that don't expose `.shutdown()`). `on_error()`'s
reconnect path also checks `_closing` immediately before emitting
`'reconnecting'` and before its retry sleep, and swallows a `RuntimeError`
from the emitter at debug level in case a call slips through the window
between that check and the emit.

Two behaviour changes are worth knowing about. `close()` can now block for
up to 2 seconds if the receiver thread is inside `on_error()`'s reconnect
backoff sleep when `close()` is called, where it previously returned
immediately -- the wait is bounded and lets that thread wind down cleanly
instead of leaking past `close()`. And the emitter is torn down only after
`client.close()` and the thread join have run, so the `'close'`/`'error'`
events a live disconnect legitimately triggers are still delivered to any
listener registered with `bus.on(...)` before the emitter itself goes away.

## 2.8.5a2

`EventSchedulerInterface.update_scheduled_event()` emitted
`mycroft.schedule.update_event`, but the scheduler
(`ovos_bus_client.util.scheduler.EventScheduler`) only ever listened on
`mycroft.scheduler.update_event`. The topic mismatch made the call a silent
no-op: no error, the event just never updated. Fixed by emitting the
spelling the scheduler actually listens on.

`close()` used to only close the currently-active websocket object. A
client caught inside `on_error()`'s reconnect backoff (sleep, recreate the
websocket, recurse into `run_forever()` -- all on the same thread
`run_in_thread()` started) ignored that and reconnected again after
`close()` had already returned, so the receiver thread could outlive
`close()` indefinitely instead of stopping within a bounded join. `close()`
now sets a `_closing` flag that the reconnect path checks before sleeping,
before recreating the websocket, and before recursing, so a client mid-
backoff actually stops.

The flag is initialised in `__init__` and reset in `run_in_thread()`
BEFORE the new thread is started, not inside `run_forever()`'s body: a
`close()` landing between `run_in_thread()` returning and the thread
actually reaching `run_forever()` would otherwise be undone the instant
the thread got there, and the client would reconnect right after being
told to close.

`AsyncMessageBusClient.emit()` now puts the same wire frames as
`MessageBusClient.emit()` for the same `Message`, including the legacy
intent-topic and namespace twins (`OVOS_BUS_EMIT_LEGACY` /
`OVOS_BUS_WIRE_LEGACY_TWINS` still gate them the same way on both clients).
Earlier alphas of the async client only sent the canonical frame, so a
producer that switched onto it silently stopped emitting the V0-compat
twins. `AsyncMessageBusClient` also gained a `connected` property matching
`MessageBusClient`'s connection-liveness semantics, for consumers that check
`getattr(bus, "connected", None)` against either client.

## 2.8.4a3

Importing `ovos_bus_client.session` no longer emits an ovos-config
deprecation notice. The module-level default `Session` resolves its default
lang by reading `Configuration()` directly instead of calling the
deprecated `get_default_lang()`. The `ovos-config` floor is now `1.0.0`.

## 2.8.4a1

Added an escape hatch for the namespace wire twin added in 2.8.3a1:
`OVOS_BUS_WIRE_LEGACY_TWINS` (env var) or `websocket.wire_legacy_twins`
(config key). Default is `True`. Turn it off only if you know no listener
on the bus still needs the real legacy-spelled wire frame.

## 2.8.3a1

Every canonical (`ovos.*`) emit of a topic in `MIGRATION_MAP` now also puts
a real second wire frame on the legacy spelling, not just intent-dispatch
topics as before. This closes the gap for the actual supported population:
stable `ovos-bus-client` 1.5.0 and anything older, which has no
`NamespaceTranslator` at all and never sees a canonical-only emit reach a
legacy-spelled subscription.

Known quirk: a receiver running an alpha between 2.2.0a1 and 2.8.2a1 already
bridges both spellings locally from the canonical frame alone. It is not a
supported configuration (only the latest prerelease is supported), and it
now double-delivers every migrated topic, because it gets both the local
bridge and the new wire twin. Upgrade any such receiver to the current
alpha.

## 2.8.2a1

`Session.__init__` and `get_message_lang()` used to call deprecated
`ovos_config.locale` helpers on every construction, firing a
`DeprecationWarning` on every utterance. Fixed: the tz path reads
`get_config_tz()` directly; the lang path keeps calling the real helper
through a small shared cache-aware wrapper, since `ovos-config` stable
still keeps a private lang cache that `Configuration()` does not see.

## 2.8.1a1

Fixed a regression in double-registration handling. Wrapping every
registration in a fresh closure (added for the intent-topic bridge and the
namespace-migration mirror guard) broke the old behavior where registering
the same handler twice on one topic collapsed onto one listener. `on()`
already reused the wrapper for a repeat `(event_name, func)` pair; `once()`
did not, so a handler bound via `once()` to both spellings of a mirrored
topic could fire twice. `once()` now goes through the same dedup path as
`on()`.

## 2.8.0a1

Added the legacy intent-topic bridge: a wire twin on emit, modernization on
receive. Old cores build the per-intent dispatch topic as
`<skill_id>:<intent_name>.intent` (leaking the padatious resource file
extension); current `ovos-workshop` builds `<skill_id>:<intent_name>`. This
release bridges both spellings so an old core and a new skill (or vice
versa) still talk to each other. Documented in full in
`docs/namespace-migration.md`. See RULE 1 (send) / RULE 2 (receive) in
`ovos_bus_client/client/client.py`.

## 2.7.3a1

Fixed the bus CLIs (`ovos-speak`, `ovos-listen`, etc.) hanging forever when
the messagebus is unreachable.

## 2.7.2a1

`blacklisted_pipelines` deployment default is now seeded from config
instead of a hardcoded empty default.

## 2.7.1a1

A malformed `Session` on an inbound message is now rejected instead of
silently accepted.

## 2.7.0a1

Legacy `Session.context` unified onto the canonical `intent_context` field.

## 2.6.0a1 - 2.6.5a1

Session/registry hardening: canonical Session list/dict fields always
deserialize to empty containers instead of `None`; `SessionManager` keeps
one live `Session` per id (singleton, no more duplicate instances);
`Session.update_from` applies SESSION-1 deserialization semantics;
`SessionManager` subclasses the `ovos-spec-tools` registry; the namespace
bridge for a topic pair now bridges its counterpart on receive rather than
emitting it as a second wire message; malformed bus/GUI frames are
discarded instead of tearing down the connection; the bus-connected state
is cleared on close/error.

## 2.5.0a1 - 2.5.1a3

`SessionManager` merges `intent_context` entry-by-entry
(OVOS-CONTEXT-1 §5.3) instead of replacing the whole dict. A mirrored
namespace payload is translated onto its counterpart topic correctly.
`ovos.session.sync` uses the client's own `LEGACY_SESSION_SYNC` string
constant rather than a `SpecMessage` enum member: SESSION-2 §2.7 defines no
push topic for session sync, so the topic has no spec-tools counterpart to
borrow.

## 2.4.0a1 - 2.4.1a1

`Session` subclasses `ovos_spec_tools.Session` (canonical SESSION-1) with a
back-compat shim. An unset `site_id` stays absent instead of being
fabricated as `"unknown"` (BRIDGE-1 §3.3).

## 2.3.0a1 - 2.3.0a2

Namespace migration now uses the shared `NamespaceTranslator` from
`ovos-spec-tools` instead of inline migration logic, with both flags on by
default.

## 2.2.0a1

Namespace migration became **opt-in by default turned on**: both
`modernize` and `emit_legacy` default to `True`, wired through
`MessageBusClient` directly, with handler dedup for dual-listening
callbacks (see `docs/namespace-migration.md`).

## 2.1.2a2

The transparent legacy `<->` `ovos.*` namespace migration first landed as
opt-in (both flags default `False`). `EnclosureAPI` deprecated in favor of
`ovos-gui-api-client`.

## 2.1.0a1 - 2.1.2a1

`Message` now subclasses `ovos_spec_tools.Message` with no API break.
Restored legacy AES encryption at the websocket transport edge. Websocket
`on_error` callbacks that are not exceptions are now ignored instead of
raising.

## 2.0.0a1 - 2.0.0a4

Major version bump. The HiveMind agent protocol entry point
(`hivemind.agent.protocol`) and the solver entry point
(`neon.plugin.solver`) were removed from this package — see
`docs/migration.md`. Language tags now go through
`ovos_spec_tools.standardize_lang`. Test coverage raised from 19% to 93%
real / 67% pytest-cov.
