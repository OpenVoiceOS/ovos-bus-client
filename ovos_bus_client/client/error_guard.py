"""Emitters whose ``error`` listeners cannot raise.

pyee sends the exception of a raising ``error`` listener to ``emit("error")``
again, which calls every ``error`` listener again, without end. These emitters
wrap each ``error`` listener when it is registered, so that an exception it
raises is logged one time and goes no further. pyee keeps the dispatch, the
threads, the order and the removal of ``once`` listeners.
"""
import inspect

from ovos_utils.log import LOG

try:
    from pyee.asyncio import AsyncIOEventEmitter
except (ImportError, ModuleNotFoundError):
    from pyee import AsyncIOEventEmitter
try:
    from pyee import ExecutorEventEmitter
except (ImportError, ModuleNotFoundError):
    from pyee.executor import ExecutorEventEmitter


def _log_listener_error(exc):
    LOG.error("error listener raised: %r", exc, exc_info=exc)


async def _await_logged(awaitable):
    try:
        await awaitable
    except Exception as exc:
        _log_listener_error(exc)


def _logging_listener(listener, wrap_awaitable):
    def guarded(*args, **kwargs):
        try:
            result = listener(*args, **kwargs)
        except Exception as exc:
            _log_listener_error(exc)
            return None
        # a coroutine function, or the once() wrapper of one, returns a coroutine
        if wrap_awaitable and inspect.isawaitable(result):
            return _await_logged(result)
        return result
    return guarded


class _ErrorGuard:

    # only an asyncio emitter schedules the awaitable that a listener returns
    _schedules_awaitables = False

    # k is the function of the caller, v is what pyee stores and calls
    def _add_event_handler(self, event, k, v):
        if event == "error":
            v = _logging_listener(v, self._schedules_awaitables)
        super()._add_event_handler(event, k, v)


class GuardedExecutorEmitter(_ErrorGuard, ExecutorEventEmitter):
    pass


class GuardedAsyncIOEmitter(_ErrorGuard, AsyncIOEventEmitter):
    _schedules_awaitables = True
