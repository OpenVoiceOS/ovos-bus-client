# High-level APIs

<!-- agent-hint
covers: GUIInterface, GUIWidgets, OCPInterface, OCPQuery, the audio, video and web service interfaces, HandlerLifecycle, EnclosureAPI
source: ovos_bus_client/apis/gui.py, ovos_bus_client/apis/ocp.py, ovos_bus_client/apis/enclosure.py, ovos_bus_client/handler.py
generated: no
verify: python3 docs/check_examples.py
see: scheduler.md, client.md
-->

The `apis` modules build the bus messages of a subsystem for you. Each class takes a `bus` argument. [Scheduled events](scheduler.md) has its own page.

## GUIInterface

`GUIInterface(skill_id, bus=None, config=None, ui_directories=None)` is in `ovos_bus_client.apis.gui`. It sends the GUI messages of one namespace, the `skill_id`.

```python
from ovos_bus_client.apis.gui import GUIInterface

gui = GUIInterface("my.skill", bus=bus)
gui["temperature"] = 24
gui.show_page("weather")
```

A value is sent when a page is on show, so set values before `show_page`. `show_page` sends `gui.value.set` with all values, then `gui.page.show`. Each message of `GUIInterface` has `skill_id` in the context and `__from` in the data. The notification methods are the exception. `show_notification` and `show_controlled_notification` have `sender` in the data. `remove_controlled_notification` has neither.

| Method | Effect |
|---|---|
| `show_page(name, override_idle, override_animations, index, remove_others)` | Shows one page |
| `show_pages(page_names, index, override_idle, override_animations, remove_others)` | Shows a list of pages |
| `remove_page(page)`, `remove_pages(page_names)`, `remove_all_pages(except_pages)` | Removes pages |
| `show_text`, `show_image`, `show_animated_image`, `show_html`, `show_url` | Shows a ready-made page |
| `show_notification`, `show_controlled_notification`, `remove_controlled_notification` | Notifications |
| `show_input_box`, `remove_input_box` | A text input |
| `send_event(event_name, params)` | Sends `gui.event.send` |
| `register_handler(event, handler)` | Subscribes `<skill_id>.<event>` |
| `clear()` | Removes all values and pages |
| `release()` | `clear()` and `mycroft.gui.screen.close` |

`show_image` and `show_animated_image` turn a local file into a `data:` URI. A page name that ends in `.qml` loses the suffix, with a warning. `gui.disable_gui` in the configuration stops the page and value messages.

`GUIWidgets(bus)` sends `ovos.widgets.display`, `ovos.widgets.update` and `ovos.widgets.remove`. `extend_about_data(about_data, bus)` adds entries to the "About" screen.

## OCPInterface

`OCPInterface(bus=None)`, in `ovos_bus_client.apis.ocp`, controls the OVOS Common Play player.

| Method | Topic |
|---|---|
| `play(tracks, utterance=None, source_message=None, *, disambiguation=None)` | `ovos.common_play.play` |
| `queue(tracks)` | `ovos.common_play.playlist.queue` |
| `populate_search_results(tracks, replace=True, sort_by_conf=True)` | `ovos.common_play.search.populate` |
| `pause()`, `resume()`, `stop()`, `next()`, `prev()` | `ovos.common_play.pause` and the matching topics. `prev` uses `ovos.common_play.previous` |
| `seek_forward(seconds)`, `seek_backward(seconds)` | `ovos.common_play.seek` |
| `get_track_length()`, `get_track_position()` | Asks the player and waits. Milliseconds |
| `set_track_position(miliseconds)` | `ovos.common_play.set_track_position` |
| `track_info()`, `available_backends()` | Asks the player and waits |

A track is a `MediaEntry`, a `Playlist` or a dict from `ovos-utils`. `play` and `queue` need a list of tracks.

`OCPAudioServiceInterface`, `OCPVideoServiceInterface` and `OCPWebServiceInterface` control the `ovos.audio.service`, `ovos.video.service` and `ovos.web.service` topics. `ClassicAudioServiceInterface` is deprecated.

### OCPQuery

`OCPQuery(query, bus, media_type, config)` sends a media search on the bus and collects the answers. It does not search the media provider plugins. The prereleases of `ovos-ocp-pipeline-plugin` search those themselves. `send()` sends `ovos.common_play.query`, `wait()` waits and `results` holds the replies.

| Config key | Default |
|---|---|
| `min_timeout` | `5` |
| `max_timeout` | `15` |
| `allow_extensions` | `True` |
| `early_stop_thresh` | `85` |
| `early_stop_grace_period` | `0.5` |

A search with no media type waits 3 seconds more than `max_timeout`.

Limits:

- The query waits 3 seconds for a GUI that nothing uses ([#502](https://github.com/OpenVoiceOS/ovos-bus-client/issues/502)).
- The query ends early when a skill already works on another search ([#495](https://github.com/OpenVoiceOS/ovos-bus-client/issues/495)).

## Handler reports

`HandlerLifecycle` reports the run of a handler to the orchestrator. It emits `mycroft.skill.handler.start`, then `.complete` or `.error`. The `.error` message carries `exception`. The exception is raised again.

```python
from ovos_bus_client.handler import HandlerLifecycle

with HandlerLifecycle(bus, message, skill_id="my.plugin", handler_name="answer"):
    answer(message)
```

The decorator `report_handler_lifecycle(bus, skill_id=None, handler_name=None, data=None)` does the same for a function that takes the message.

## EnclosureAPI

`ovos_bus_client.apis.enclosure.EnclosureAPI` is deprecated. It sends the `enclosure.*` messages of the Mycroft Mark 1. It moved to `ovos-gui-api-client`:

```python
from ovos_gui_api_client import EnclosureAPI
```

---
[← Prev](waiter_and_collector.md) · [Home](index.md) · [Next →](scheduler.md)
