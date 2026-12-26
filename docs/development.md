# Development

<!-- agent-hint
covers: repository layout, tests, CI workflows, releases
source: pyproject.toml, .github/workflows/
generated: no
verify: python3 docs/check_examples.py
see: testing.md
-->

This page is for work on the package itself.

## Layout

| Path | Content |
|---|---|
| `ovos_bus_client/client/client.py` | `MessageBusClient`, `GUIWebsocketClient` |
| `ovos_bus_client/client/async_client.py` | The async client |
| `ovos_bus_client/client/waiter.py`, `collector.py` | Waits for replies |
| `ovos_bus_client/client/error_guard.py` | The `error` event of the emitters |
| `ovos_bus_client/message.py` | `Message`, `GUIMessage`, `CollectionMessage` |
| `ovos_bus_client/session.py` | `Session`, `SessionManager` |
| `ovos_bus_client/conf.py` | Configuration readers |
| `ovos_bus_client/send_func.py` | `send` |
| `ovos_bus_client/scripts.py` | Command line tools |
| `ovos_bus_client/handler.py` | Handler reports |
| `ovos_bus_client/util/scheduled_events/` | The scheduler service |
| `ovos_bus_client/apis/` | `gui`, `ocp`, `enclosure`, `events`, `scheduler` |
| `test/unittests/` | Tests |
| `benchmarks/` | Client benchmarks |

## Tests

```bash
uv venv
uv pip install --python .venv/bin/python --prerelease=allow -e ".[test]"
.venv/bin/pytest test/unittests
```

## Benchmarks

`benchmarks/bench_async_vs_sync.py` compares the two clients with a stubbed transport. `benchmarks/bench_async_vs_sync_ws.py` uses a loopback WebSocket server.

```bash
.venv/bin/python benchmarks/bench_async_vs_sync.py --n 2000 --concurrency 200
.venv/bin/python benchmarks/bench_async_vs_sync_ws.py --n 500
```

## CI

| Workflow | Check |
|---|---|
| `build-tests.yml` | The tests, and the tests again with `OVOS_BUS_ASYNC_SENDER=1` |
| `lint.yml` | `ruff` |
| `coverage.yml` | Coverage of `ovos_bus_client`, at least 65 percent |
| `license_check.yml` | Licenses of the dependencies |
| `pip_audit.yml` | Known vulnerabilities |

## Releases

A merge into `dev` publishes an alpha to PyPI (`release_workflow.yml`). A push to `master` publishes a stable release (`publish_stable.yml`). The workflows change `ovos_bus_client/version.py`. Do not edit it. `pyproject.toml` reads the version from that file.

## Changes

Pull requests go to `dev`. Commit titles follow [Conventional Commits](https://www.conventionalcommits.org/). Use `feat:` only for a change that a user can see. Many OVOS components depend on this package, so keep its dependencies few.

---
[← Prev](namespace-migration.md) · [Home](index.md)
