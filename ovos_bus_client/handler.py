"""Framework -> orchestrator handler-completion reporting.

ovos-core is the only emitter of the PIPELINE-1 §8 handler-lifecycle trio
(``ovos.intent.handler.{start,complete,error}``). It does not time a handler
itself: it observes a private done-signal, the
``mycroft.skill.handler.{start,complete,error}`` topics, that the framework
emits around each handler invocation. :class:`HandlerLifecycle` emits that
signal for any in-process dispatcher: an ``OVOSSkill``, or a pipeline plugin
that runs handlers without one (converse, persona, fallback, common-query,
stop).

The signal is implementation, NOT specification, and its topics are not in
the ovos-spec-tools migration map.

``ovos_core.intent_services.dispatcher`` correlates a signal to a dispatch by
``message.context["skill_id"]`` and the session id in ``message.context``. On
the error path it reads ``message.data["exception"]``.

Example
-------
>>> from ovos_bus_client.handler import HandlerLifecycle
>>> with HandlerLifecycle(bus, message, skill_id="ovos-persona",
...                        handler_name="ask_persona"):
...     handler(message)  # start emitted on enter, complete on clean exit,
...                        # error emitted (and re-raised) on exception

Each adopter may preserve its own existing payload via ``data=...``. For
example, ovos-workshop keeps its historical ``{"name": ...}`` shape:

>>> with HandlerLifecycle(self.bus, message, skill_id=self.skill_id,
...                        data={"name": get_handler_name(handler)}):
...     handler(message)
"""
from functools import wraps
from typing import Optional, Any, Callable

from ovos_bus_client.message import Message

#: Default base topic for the framework done-signal. Matches ovos-workshop's
#: ``OVOSSkill.add_event(..., handler_info='mycroft.skill.handler')`` exactly,
#: so emissions from this helper are indistinguishable to the orchestrator.
DEFAULT_HANDLER_INFO = "mycroft.skill.handler"


class HandlerLifecycle:
    """Context manager that reports a handler's lifecycle to the orchestrator.

    Emits the framework done-signal around a handler invocation:

    * on ``__enter__``: ``<handler_info>.start``
    * on clean ``__exit__``: ``<handler_info>.complete``
    * on ``__exit__`` with an exception: ``<handler_info>.error`` (then the
      exception is **re-raised** — this helper never suppresses it).

    Each emission is ``message.forward(...)``, so the context and the session
    of the triggering message are kept.

    Args:
        bus: anything with ``.emit(Message)``.
        message: the triggering ``Message``.
        skill_id: the dispatching skill/plugin id, written to
            ``context["skill_id"]`` of each emission.
        handler_name: gives the payload ``{"handler": handler_name}`` when
            ``data`` is not given.
        data: payload of every emission. A copy is sent each time, and
            ``{"exception": ...}`` is added to it on the error path.
        handler_info: base topic of the signal. A false value disables
            emission.
    """

    def __init__(self, bus: Any, message: Message,
                 skill_id: Optional[str] = None,
                 handler_name: Optional[str] = None,
                 data: Optional[dict] = None,
                 handler_info: str = DEFAULT_HANDLER_INFO):
        self.bus = bus
        self.message = message
        self.skill_id = skill_id
        self.handler_name = handler_name
        self.data = data
        self.handler_info = handler_info

    def _payload(self, extra: Optional[dict] = None) -> dict:
        if self.data is not None:
            data = dict(self.data)
        elif self.handler_name is not None:
            data = {"handler": self.handler_name}
        else:
            data = {}
        if extra:
            data.update(extra)
        return data

    def _emit(self, suffix: str, data: dict) -> None:
        if not self.handler_info:
            return
        msg = self.message.forward(self.handler_info + suffix, data)
        if self.skill_id is not None:
            msg.context["skill_id"] = self.skill_id
        self.bus.emit(msg)

    def start(self) -> None:
        """Emit ``<handler_info>.start``."""
        self._emit(".start", self._payload())

    def complete(self) -> None:
        """Emit ``<handler_info>.complete``."""
        self._emit(".complete", self._payload())

    def error(self, exception: BaseException) -> None:
        """Emit ``<handler_info>.error`` with ``data["exception"]``."""
        self._emit(".error", self._payload({"exception": repr(exception)}))

    def __enter__(self) -> "HandlerLifecycle":
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        if exc_val is not None:
            self.error(exc_val)
        else:
            self.complete()
        return False  # the exception is never suppressed


def report_handler_lifecycle(bus: Any,
                             skill_id: Optional[str] = None,
                             handler_name: Optional[str] = None,
                             data: Optional[dict] = None,
                             handler_info: str = DEFAULT_HANDLER_INFO
                             ) -> Callable:
    """Decorator wrapping a ``handler(message)`` with :class:`HandlerLifecycle`.

    The wrapped callable takes the triggering ``Message`` as its first
    positional argument. ``handler_name`` defaults to the ``__name__`` of the
    function. The other arguments are those of :class:`HandlerLifecycle`.

    Example::

        @report_handler_lifecycle(bus, skill_id="ovos-stop",
                                  handler_name="handle_stop")
        def handle_stop(message):
            ...
    """
    def decorator(func: Callable) -> Callable:
        name = handler_name if handler_name is not None else getattr(
            func, "__name__", None)

        @wraps(func)
        def wrapper(message: Message, *args, **kwargs):
            with HandlerLifecycle(bus, message, skill_id=skill_id,
                                  handler_name=name, data=data,
                                  handler_info=handler_info):
                return func(message, *args, **kwargs)

        return wrapper

    return decorator
