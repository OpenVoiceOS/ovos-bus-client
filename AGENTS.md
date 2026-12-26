# AGENTS.md

`ovos-bus-client` is the Python client of the OVOS message bus. It defines `MessageBusClient`, `AsyncMessageBusClient`, the message and session classes, and the scheduler service. Many OVOS components depend on it, so a change here reaches all of them.

The bus has no authentication. Do not add code or text that exposes it on a network.

## Map

| Path | Content |
|---|---|
| `ovos_bus_client/client/` | Sync and async clients, waiter, collector |
| `ovos_bus_client/message.py`, `session.py` | Messages and sessions |
| `ovos_bus_client/apis/`, `handler.py` | GUI, media playback, scheduler client, handler reports |
| `ovos_bus_client/util/scheduled_events/` | Scheduler service |
| `ovos_bus_client/scripts.py` | Console scripts in `pyproject.toml` |
| `test/unittests/` | Tests |
| `docs/index.md` | Documentation index |

## Test and lint

`.github/workflows/build-tests.yml` runs the tests two times, the second time with `OVOS_BUS_ASYNC_SENDER=1`. `.github/workflows/lint.yml` runs `ruff`. `.github/workflows/coverage.yml` sets the coverage floor of 65 percent.

```bash
uv venv
uv pip install --python .venv/bin/python --prerelease=allow -e ".[test]"
.venv/bin/pytest test/unittests
OVOS_BUS_ASYNC_SENDER=1 .venv/bin/pytest test/unittests
ruff check .
python3 docs/check_examples.py
```

No workflow runs `docs/check_examples.py`. Run it after a change to the documentation or to a documented value.

## Rules

- Work on a feature branch. Open pull requests against `dev`.
- Do not edit `ovos_bus_client/version.py`. The release workflows change it.
- Use conventional commit titles. Use `feat:` only for a change that a user can see.
- A regression test fails before the fix and passes after it.
- Declare dependencies in `pyproject.toml`, with a floor pin such as `ovos-spec-tools[langcodes]>=1.12.0a1`. Use `uv`. Do not depend on a git URL.
- Keep the four console scripts working when you change the connect or send API.
- Keep the old topic names and `Message.publish` unless no consumer uses them.
- Change the documentation in the same pull request as the behaviour.
- A pull request body and an issue start with an AI disclosure that names the model.
