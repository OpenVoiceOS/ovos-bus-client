# Scheduled events

<!-- agent-hint
covers: EventSchedulerInterface, SchedulerClient, ScheduledEventService, schedule timing, identity, misfires, the store, bus topics, the mycroft.scheduler topics
source: ovos_bus_client/apis/scheduler.py, ovos_bus_client/apis/events.py, ovos_bus_client/util/scheduled_events/, ovos_bus_client/util/scheduler.py
generated: no
verify: python3 docs/check_examples.py
see: apis.md, configuration.md
-->

The scheduler sends a named event on the bus at a given time, one time or again and again. Alarms, timers, reminders and maintenance jobs use it. It implements OVOS-SCHEDULER-1.

The service is `ScheduledEventService`, in `ovos_bus_client.util.scheduled_events`. `ovos-core` starts it under the name `EventScheduler`, from `ovos_bus_client.util.scheduler`. A component uses `EventSchedulerInterface`, which extends `SchedulerClient`.

## Schedule an event

```python
from datetime import datetime, timedelta, timezone
from ovos_bus_client.apis.events import EventSchedulerInterface

events = EventSchedulerInterface(bus=bus, skill_id="my.skill")

schedule_id = events.schedule(
    "wakeup",
    handler=handle_wakeup,
    at=datetime.now(timezone.utc) + timedelta(minutes=5),
    data={"alarm": "kitchen"},
)
```

The event on the bus is `my.skill.wakeup`. `schedule` subscribes the handler, sends the request and waits for the answer. A refusal, or no answer in 3 seconds, raises `SchedulerError`.

Give exactly one time argument:

| Argument | Meaning |
|---|---|
| `at` | One instant, a `datetime` |
| `in_seconds` | One delay from the time of the request |
| `every` | A fixed period, for example `{"seconds": 3600}` |
| `local` | A wall-clock rule, for example `{"time": "07:30", "zone": "Europe/Lisbon", "days": ["mon"]}` |

A `datetime` with no time zone raises `ValueError` unless you give `zone`. A fixed period keeps its phase when one event is late. A `local` rule uses the named zone. When a clock change skips the time, the event comes at the first instant after the gap. When the time occurs two times, the event comes at the first one. While the service runs, a delay follows the monotonic clock.

`every` and `local` schedules accept `until` (an instant) or `count` (a number of events). `ephemeral=True` keeps the schedule in the memory of the scheduler only. The schedule is lost when the scheduler stops. The end of your process does not remove it. To remove it, call `cancel` before your process stops. `context` replaces the context that the schedule stores.

`data` must be a JSON object of at most 16384 bytes. `context` has no size limit.

## Identity

The pair (skill_id, id) identifies a schedule. A second `schedule` with the same pair replaces the first one. Without `schedule_id`, the id is the event name. So a component can create its schedules again at each start. The replacement keeps the history of the first one: an alarm does not ring a second time, and the `count` budget does not start again. To start over, cancel first.

`cancel(schedule_id)` removes the schedule and the handler. It returns `False` when there is no such schedule. `get(schedule_id)` returns the stored `record` and the computed `state`, or `None`. When only another component has a schedule with that id, both raise `SchedulerError`. `list()` returns all schedules of the component.

`reschedule` changes one part of a schedule:

```python
events.reschedule("wakeup", data={"alarm": "bedroom"})
```

`is_available()` tells whether a scheduler answers on the bus. It waits up to 0.5 seconds and keeps the answer.

## The fired event

The event carries the `data` of the schedule and the context of the request that made it. The scheduler adds one block:

```python
message.context["scheduler"]  # {"id", "skill_id", "due", "fired", "remaining"}
```

So a handler answers the same device and session as the request. A session in that context can be old when the event fires.

## Missed events

An event is missed when the scheduler cannot send it within `grace_s` seconds (default 60) after its time. `misfire` sets what happens to the older events:

| `misfire` | Effect |
|---|---|
| `late` | Sends the most recent one and drops the others. This is the default |
| `skip` | Sends none |
| `all` | Sends each one, the oldest first |

One pass handles up to 10000 due times of one schedule, and the next passes handle the rest. So with a longer backlog, `late` sends one event in each pass.

Events that are still within `grace_s` are sent in each case. For a schedule with missed events, the scheduler emits `ovos.scheduler.missed` with the missed and the late times. It emits this message before it sends the late events. At a start, it emits `ovos.scheduler.ready` before it handles the events that came due while it was stopped. The `missed` list then also names the times that are within `grace_s`.

A device with no battery clock can start with a time in the past. The scheduler then accepts requests but sends no events. It continues when the clock catches up or `system.clock.synced` arrives.

## Delivery

The store is `schedule.json` in the XDG state directory, for example `~/.local/state/mycroft/schedule.json`. The scheduler writes each change with an atomic replace. It can send one event two times after a crash. The client drops the repeat: a handler of `schedule` runs one time for each (id, due). The client keeps this record in memory only. When a repeat must not happen, store `message.context["scheduler"]["due"]` with the effect and compare it. A handler that you subscribe yourself must always do this.

## Bus topics

| Topic | Use |
|---|---|
| `ovos.scheduler.schedule` | Create or replace |
| `ovos.scheduler.cancel` | Delete |
| `ovos.scheduler.get` | Read one |
| `ovos.scheduler.list` | Read all of one owner |
| `ovos.scheduler.ready` | The service loaded its store. The replay of missed events comes after it |
| `ovos.scheduler.missed` | Events were missed or late |

Each request topic has a `.response` topic. A component in `scheduler.admins` (empty by default) can `list` and `cancel` with the scope `*`, which reaches all owners. This prevents mistakes only: on a bus with no authentication, any process can claim any `skill_id`.

## Run the service

```python
from ovos_bus_client.util.scheduled_events import ScheduledEventService

service = ScheduledEventService(bus)
```

The constructor is `ScheduledEventService(bus, store_path=None, autostart=True, admins=None)`. It is a daemon thread. Run one service on a bus.

## The mycroft.scheduler topics

The `mycroft.scheduler.*` topics and the methods `schedule_event`, `schedule_repeating_event`, `update_scheduled_event`, `cancel_scheduled_event` and `get_scheduled_event_status` work and are deprecated. The same service answers them. Write code with the methods above. On first start, the service copies a store that is in the XDG configuration directory. It leaves the original file.

## Limits

- Schedules that share one event name remove each other's handlers when you cancel or replace one ([#481](https://github.com/OpenVoiceOS/ovos-bus-client/issues/481)). Give each schedule its own event name.
- The `all` policy is not in OVOS-SCHEDULER-1 ([#476](https://github.com/OpenVoiceOS/ovos-bus-client/issues/476)).
- `fired_late` is a list, and the specification gives one instant ([#499](https://github.com/OpenVoiceOS/ovos-bus-client/issues/499)).
- One stored schedule with an event name that the bus does not accept stops the scheduler after a restart ([#506](https://github.com/OpenVoiceOS/ovos-bus-client/issues/506)).

---
[← Prev](apis.md) · [Home](index.md) · [Next →](scripts.md)
