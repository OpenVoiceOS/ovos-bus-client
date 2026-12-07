"""Emitters whose ``error`` listeners cannot call themselves again.

pyee sends the exception of a raising ``error`` listener to ``emit("error")``
again, which calls every ``error`` listener again, without end. These emitters
call each ``error`` listener in the order of registration, and log an
exception that a listener raises one time.
"""
import asyncio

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


class _ErrorGuard:

    def _run_error_listener(self, listener, args, kwargs):
        listener(*args, **kwargs)

    def emit(self, event, *args, **kwargs):
        # with no listener pyee raises the exception: keep that
        listeners = self.listeners("error") if event == "error" else []
        if not listeners:
            return super().emit(event, *args, **kwargs)
        for listener in listeners:
            try:
                self._run_error_listener(listener, args, kwargs)
            except Exception as exc:
                _log_listener_error(exc)
        return True


class GuardedExecutorEmitter(_ErrorGuard, ExecutorEventEmitter):
    pass


class GuardedAsyncIOEmitter(_ErrorGuard, AsyncIOEventEmitter):

    def _run_error_listener(self, listener, args, kwargs):
        result = listener(*args, **kwargs)
        if asyncio.iscoroutine(result):
            task = asyncio.ensure_future(result)
            task.add_done_callback(self._log_task_error)

    @staticmethod
    def _log_task_error(task):
        if not task.cancelled() and task.exception() is not None:
            _log_listener_error(task.exception())
