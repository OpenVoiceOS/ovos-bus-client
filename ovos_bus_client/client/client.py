
import errno
import random
import socket
import time
from copy import deepcopy

from ovos_utils import json_dumps

from os import getpid
import queue as _queue
from threading import Event, Lock, RLock, Thread
from typing import Union, Callable, Any, Dict, List, Optional
from uuid import uuid4

from ovos_utils.log import LOG
try:
    from pyee import ExecutorEventEmitter
except (ImportError, ModuleNotFoundError):
    from pyee.executor import ExecutorEventEmitter

from websocket import (WebSocketApp,
                       WebSocketAddressException,
                       WebSocketConnectionClosedException,
                       WebSocketTimeoutException)

from ovos_bus_client.client.collector import (MessageCollector, BOTH_DIRECTIONS,
                                              namespace_counterpart)
from ovos_bus_client.client.waiter import MessageWaiter
from ovos_bus_client.conf import load_message_bus_config, MessageBusClientConf, load_gui_message_bus_config
from ovos_bus_client.message import (Message, CollectionMessage, GUIMessage,
                                     MalformedMessage,
                                     encrypt_as_dict, decrypt_from_dict)
from ovos_bus_client.session import (SessionManager, Session, MalformedSession,
                                     DEFAULT_SESSION_ID, session_carrier)
from ovos_spec_tools.messages import NamespaceTranslator

# --- legacy intent-topic compat (non-normative migration tooling) ----------
#
# Old ovos-workshop releases built the per-intent dispatch topic from the
# padatious resource FILENAME, so the ``.intent`` extension leaked onto the
# wire: a skill with ``food.order.intent`` listened on
# ``<skill_id>:food.order.intent``. Current workshop is spec-pure and
# registers the canonical ``<skill_id>:food.order`` (OVOS-MSG-1 §2.1.1).
#
# Both halves of the version skew are real, so the bridge is two rules, each
# stateless and each one ``if`` block:
#
#   RULE 1 (send)    -- every canonical intent topic emitted also goes out as
#                       its ``.intent``-suffixed twin, marked as a twin. An old
#                       skill container listens only on the suffixed topic and
#                       runs a bus-client too old to bridge anything, so only a
#                       real wire frame reaches it. The canonical frame is sent
#                       first.
#   RULE 2 (receive) -- every suffixed intent topic received WITHOUT the twin
#                       marker is also dispatched locally under its canonical
#                       spelling, so a spec-pure skill hears an old core.
#
# The marker is the whole deduplication. A canonical frame plus its marked twin
# fires the canonical handlers exactly once, because rule 2 ignores marked
# frames. Unmarked suffixed traffic comes from a genuinely old emitter and is
# modernized. Nothing tracks who listens to what: a twin nobody listens to is a
# few ignored bytes.
#
# Turning the bridge off is deleting the two ``if`` blocks. Until then it rides
# the same ``emit_legacy`` flag as the namespace bridge.
from ovos_spec_tools.intent_topics import (canonical_intent_topic,
                                           intent_topic_counterpart,
                                           is_intent_topic,
                                           legacy_intent_topic)
from ovos_spec_tools.messages import MIGRATION_MAP

def _verbatim_copy(message: Message, topic: str, data: Optional[dict] = None) -> Message:
    """Retopic ``message`` onto ``topic``, carrying its context byte-for-byte.

    ``data`` replaces the payload when given (a shape-changing counterpart).

    NOT :meth:`Message.forward`. ``forward()`` re-stamps the session through
    ``SessionManager.sync_message_session``, and for the ``default`` session
    that REPLACES the carried session with the emitting process's own — the
    twin then leaves with a different ``lang`` and an emptied ``active_skills``
    than the canonical frame it is supposed to mirror. A compat twin is the
    same logical dispatch under a second spelling, so its routing, session and
    language must be identical, and its fingerprint must match the canonical
    frame's or the receive-side pair guard cannot pair them.
    """
    return Message(topic,
                   data=deepcopy(message.data if data is None else data),
                   context=deepcopy(message.context))


#: Context flag stamped on a twin intent frame. Its presence means the
#: canonical spelling of this dispatch was sent alongside it, so a receiver
#: that understands the bridge must not modernize the twin a second time.
INTENT_COMPAT_TWIN_KEY = "_intent_compat_twin"

# --- legacy namespace-migration compat (non-normative migration tooling) ---
#
# ``NamespaceTranslator.counterpart_topics()`` already tells a RECEIVING
# client to also dispatch the counterpart of an arriving frame to LOCAL
# listeners (see on_message below) -- that is enough for two processes that
# both run a modern bus-client, because either one delivers both spellings
# from a single wire frame. It is NOT enough for an old pre-spec-tools
# client: it has no translator, so it only ever hears a msg_type it is
# literally subscribed to, and a canonical-only emit never reaches its
# legacy-spelled subscription.
#
# This mirrors RULE 1 of the intent-topic bridge above, generalised from
# intent topics to every :data:`MIGRATION_MAP` topic:
#
#   RULE 1 (send)    -- every canonical (``ovos.*``) emit of a migrated topic
#                       also goes out as a REAL second wire frame on its
#                       legacy spelling, marked as a twin, payload reshaped
#                       for the legacy side. An old satellite listening only
#                       on the legacy topic runs a bus-client too old to
#                       bridge anything, so only a real wire frame reaches it.
#   RULE 2 (receive) -- a legacy emit is already bridged to local canonical
#                       listeners by the existing receive-side
#                       ``counterpart_topics()`` loop; that direction never
#                       needed a second wire frame and still doesn't, so it is
#                       untouched here.
#
# The marker is again the whole deduplication, but the namespace bridge has
# an extra receive-side hazard the intent bridge does not: unlike a suffixed
# intent topic, a legacy namespace topic (e.g. ``speak``) routinely DOES have
# local listeners in a modern process too. So a marked twin is not just
# skipped for re-modernization -- it must skip its OWN direct dispatch and
# the receive-side counterpart loop entirely, because both spellings were
# already delivered locally when the canonical frame that came before it was
# received. See on_message.
NAMESPACE_COMPAT_TWIN_KEY = "_namespace_compat_twin"

#: Escape-hatch flag (env var ``OVOS_BUS_WIRE_LEGACY_TWINS`` / config key
#: ``websocket.wire_legacy_twins``) gating :meth:`MessageBusClient.
#: _send_legacy_namespace_twin`. DEFAULT TRUE -- symmetric with
#: ``OVOS_BUS_EMIT_LEGACY``.
#:
#: #286 made every canonical (``ovos.*``) emit of a :data:`MIGRATION_MAP`
#: topic also put a real second wire frame on the legacy spelling. This is
#: the compat path for the actual supported population: the latest STABLE
#: ``ovos-bus-client`` release (1.5.0, pre-spec-tools) and anything older --
#: those clients have no :class:`NamespaceTranslator` at all, so a
#: canonical-only emit never reaches their legacy-spelled subscription
#: without a real wire twin.
#:
#: A receiver in the 2.2.0a1..2.8.2a1 ALPHA window is not a supported
#: configuration (only the latest prerelease is supported, per project
#: policy): it already bridges both spellings locally from the canonical
#: frame alone (RULE 2 above, via ``counterpart_topics()`` in
#: ``on_message``), so it double-delivers every migrated topic while
#: sharing a bus with a 2.8.3a1+ sender. That is a transient hazard of
#: running an outdated alpha, resolved by updating the receiver to
#: 2.8.3a1+ (which dedups the twin via :data:`NAMESPACE_COMPAT_TWIN_KEY`)
#: -- it is documented here, not defended against.
#:
#: Set this flag to false only on a bus where the operator knows no
#: pre-spec-tools (stable <2.x) wire listeners are present, to get the
#: bandwidth of the second frame back. A relay/hub that knows its own
#: satellite population (e.g. a HiveMind hub bridging to known-old
#: satellites) is the recommended place to scope this translation instead
#: of flipping it bus-wide.

# --- Layer-2 encryption at the transport edge (deprecated) -----------------
#
# OVOS-MSG-1 is transport-agnostic (§7 non-goals): the on-the-wire envelope
# does not define encryption. The client below bolts an AES (GCM) wrapper
# on top of the spec at its send/receive edges, controlled by the
# ``websocket.secret_key`` config. Its matching key-setup half was never
# formally implemented, so the scheme is **deprecated** — a
# :class:`DeprecationWarning` fires whenever it engages.

import json as _json
import warnings as _warnings
from os import environ


def _bus_flag(env_var: str, config_key: str, default: bool = False) -> bool:
    """Read a boolean bus flag from an env var, else the websocket config.

    The env var wins when set; otherwise ``websocket.<config_key>`` is read,
    falling back to ``default``.
    """
    val = environ.get(env_var)
    if val is not None:
        return val.strip().lower() in ("1", "true", "yes", "on")
    try:
        from ovos_config import Configuration
        return bool(Configuration().get("websocket", {}).get(config_key, default))
    except Exception:
        return default


def _encryption_keys():
    """Return ``(secret_key, allow_unencrypted)`` from current config."""
    from ovos_config.config import Configuration
    cfg = Configuration().get("websocket", {})
    secret = cfg.get("secret_key")
    # Empty/missing secret are equivalent — both disable the scheme;
    # honour the same default for ``allow_unencrypted`` in either case.
    allow_clear = cfg.get("allow_unencrypted", not secret)
    return secret, allow_clear


def _maybe_encrypt(serialized: str) -> str:
    """Wrap ``serialized`` in the legacy AES envelope when
    ``websocket.secret_key`` is configured; otherwise pass through."""
    secret, _ = _encryption_keys()
    if not secret:
        return serialized
    _warnings.warn(
        "Layer-2 envelope encryption on the websocket transport is "
        "deprecated; its key-setup half was never formally implemented "
        "and the wrapper will be removed in a future major. Suppress by "
        "unsetting `websocket.secret_key`.",
        DeprecationWarning, stacklevel=3)
    return json_dumps(encrypt_as_dict(secret, serialized))


def _as_text(raw):
    """The frame as ``str``, or None when it is not valid UTF-8.

    ``run_forever(skip_utf8_validation=True)`` makes websocket-client hand
    text frames over as ``bytes``.
    """
    if isinstance(raw, (bytes, bytearray)):
        try:
            return bytes(raw).decode("utf-8")
        except UnicodeDecodeError as e:
            LOG.warning("discarding bus frame that is not valid UTF-8: %s", e)
            return None
    return raw


def _maybe_decrypt(raw):
    """Unwrap the legacy AES envelope on inbound frames when
    ``websocket.secret_key`` is configured. Returns a plain JSON string
    suitable for :meth:`Message.deserialize`. Honours
    ``websocket.allow_unencrypted``."""
    secret, allow_clear = _encryption_keys()
    if not secret:
        return raw
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    try:
        obj = _json.loads(raw) if isinstance(raw, str) else raw
    except _json.JSONDecodeError:
        if allow_clear:
            return raw
        raise
    if isinstance(obj, dict) and "ciphertext" in obj:
        _warnings.warn(
            "Layer-2 envelope decryption on the websocket transport is "
            "deprecated; its key-setup half was never formally "
            "implemented and the wrapper will be removed in a future "
            "major.",
            DeprecationWarning, stacklevel=3)
        return decrypt_from_dict(secret, obj)
    if not allow_clear:
        raise RuntimeError(
            "received an unencrypted Message but "
            "`websocket.allow_unencrypted` is False")
    return raw


def _compute_legacy_intent_twin(message: Message,
                                translator: NamespaceTranslator) -> Optional[Message]:
    """Compute the ``.intent``-suffixed twin of an intent dispatch, or
    ``None`` if this message doesn't need one.

    Pure helper shared by :meth:`MessageBusClient._send_legacy_intent_twin`
    and its async-client equivalent so both wire clients twin identically.
    """
    if not translator.emit_legacy:
        return None
    if not is_intent_topic(message.msg_type):
        return None
    topic = legacy_intent_topic(message.msg_type)
    if topic == message.msg_type:
        return None
    twin = _verbatim_copy(message, topic)
    twin.context[INTENT_COMPAT_TWIN_KEY] = True
    return twin


#: How long a canonical frame stays a witness for the twin that follows it.
#: The emitter puts the twin on the wire in the same ``emit()`` call, so the two
#: frames are adjacent; this only has to survive queueing. It is narrow on
#: purpose, like the mirror window it sits beside.
TWIN_WITNESS_WINDOW_S = 5.0

#: Topic lookup for the witness book, with BOTH migration directions on.
#:
#: The witness asks what twin a PEER would have put on the wire beside the
#: frame just received. That is a property of the migration map, not of the
#: local ``emit_legacy`` / ``modernize`` flags: a receiver that emits nothing
#: legacy still has to recognise the legacy twin an older peer sends.
#:
#: It is used for the topic ONLY. The payload is reshaped by the receiver's
#: own translator.
_WITNESS_TOPICS = BOTH_DIRECTIONS


class TwinWitnessBook:
    """Which legacy twins this client has actually seen a canonical frame for.

    A ``_namespace_compat_twin`` marker only means "a canonical frame already
    carried this event". That holds for a twin the emitter built, and NOT for a
    frame that merely INHERITED the marker in a copied context.

    OVOS-MSG-1 §5.2 makes that inheritance conforming rather than a fault:
    ``reply`` produces "a copy of C" in which "All other context keys,
    including ``session`` (§4), are preserved unchanged". A subscriber too old
    to know the marker cannot strip it and has no reason to, since the key is
    not its own. A modern client pops the marker before local dispatch so its
    OWN descendants stay clean, but it cannot pop it inside another process.

    So the receive rule believes the marker only when the canonical frame is
    witnessed. Shared by both wire clients so they suppress identically.
    """

    def __init__(self, window: float = TWIN_WITNESS_WINDOW_S):
        self._seen: Dict[str, float] = {}
        self._lock = Lock()
        self.window = window

    @staticmethod
    def fingerprint(msg_type: str, data, context) -> Optional[str]:
        """Identify a twin frame by what is on the wire, or ``None``.

        The marker is left out: the witness is recorded from the CANONICAL
        frame, which never carries it.
        """
        try:
            ctx = {k: v for k, v in (context or {}).items()
                   if k != NAMESPACE_COMPAT_TWIN_KEY}
            return _json.dumps([msg_type, data, ctx],
                               sort_keys=True, default=str)
        except Exception:
            # Not fingerprintable, so a twin cannot be proven: the caller keeps
            # the frame. Same rule the mirror guard follows.
            return None

    def witness(self, translator, message) -> None:
        """Record the twin THIS frame would be twinned into, if any.

        The topic comes from :data:`_WITNESS_TOPICS`, the payload from the
        caller's ``translator``.
        """
        counterparts = _WITNESS_TOPICS.counterpart_topics(message.msg_type)
        if not counterparts:
            return
        topic = counterparts[0]
        if topic == message.msg_type:
            return
        try:
            payload = translator.translate_payload(
                from_topic=message.msg_type, to_topic=topic, data=message.data)
        except Exception:
            return
        fingerprint = self.fingerprint(topic, payload, message.context)
        if fingerprint is None:
            return
        now = time.monotonic()
        with self._lock:
            for key in [k for k, ts in self._seen.items()
                        if now - ts >= self.window]:
                self._seen.pop(key, None)
            self._seen[fingerprint] = now

    def is_real_twin(self, message) -> bool:
        """Was a canonical frame for this exact twin actually seen?"""
        fingerprint = self.fingerprint(
            message.msg_type, message.data, message.context)
        if fingerprint is None:
            return False
        now = time.monotonic()
        with self._lock:
            ts = self._seen.get(fingerprint)
            if ts is None:
                return False
            # Consumed on the hit: one canonical frame proves ONE twin. A
            # peer that re-emits a received frame verbatim sends a new event.
            self._seen.pop(fingerprint, None)
            if now - ts >= self.window:
                return False
            return True


def twin_witness_book(client) -> TwinWitnessBook:
    """The book for a client, created on first use.

    Built lazily rather than in ``__init__`` because both wire clients are
    widely constructed with ``__new__`` and hand-set attributes (the test suite
    does it throughout), and a receive path that assumed a constructor had run
    would break every such caller.
    """
    book = getattr(client, "_twin_witnesses", None)
    if book is None:
        book = TwinWitnessBook()
        client._twin_witnesses = book
    return book


def _compute_legacy_namespace_twin(message: Message,
                                   translator: NamespaceTranslator,
                                   wire_legacy_twins: bool) -> Optional[Message]:
    """Compute the legacy-spelled twin of a canonical namespace emit, or
    ``None`` if this message doesn't need one.

    Pure helper shared by :meth:`MessageBusClient._send_legacy_namespace_twin`
    and its async-client equivalent so both wire clients twin identically.
    """
    if not translator.emit_legacy:
        return None
    if not wire_legacy_twins:
        return None
    if message.msg_type in MIGRATION_MAP:
        return None
    if is_intent_topic(message.msg_type):
        return None
    counterparts = translator.counterpart_topics(message.msg_type)
    if not counterparts:
        return None
    topic = counterparts[0]
    if topic == message.msg_type:
        return None
    payload = translator.translate_payload(
        from_topic=message.msg_type, to_topic=topic, data=message.data)
    twin = _verbatim_copy(message, topic)
    twin.data = payload
    twin.context[NAMESPACE_COMPAT_TWIN_KEY] = True
    return twin


# errno values connect()/send()/recv() return when the peer, or the route to
# it, is gone. Every one of them means "the bus is not reachable right now",
# which a reconnect cures -- exactly like ECONNREFUSED/ECONNRESET, which
# on_error() already treats as routine. EPERM is on the list because a
# Kubernetes service mesh (Cilium's socket load balancer) answers connect()
# with EPERM while a Service has no ready endpoint, i.e. for the whole time
# the messagebus pod is being recreated.
_TRANSPORT_ERRNOS = frozenset(
    getattr(errno, name) for name in (
        "EPERM", "EACCES", "EHOSTUNREACH", "ENETUNREACH", "ENETDOWN",
        "EHOSTDOWN", "ETIMEDOUT", "EPIPE", "ENOTCONN", "EBADF",
        "ECONNABORTED", "EADDRNOTAVAIL")
    if hasattr(errno, name))


def _is_transport_error(error: BaseException) -> bool:
    """True for socket-level failures that mean the bus is unreachable.

    These are logged as a one-line warning and answered with a reconnect;
    anything else is an unexpected exception that keeps its traceback and
    the ``error`` event.
    """
    if isinstance(error, (ConnectionError, socket.timeout, socket.gaierror,
                          WebSocketAddressException,
                          WebSocketTimeoutException)):
        return True
    return isinstance(error, OSError) and error.errno in _TRANSPORT_ERRNOS


class MessageBusClient:
    """The Mycroft Messagebus Client

    The Messagebus client connects to the Mycroft messagebus service
    and allows communication with the system. It has been extended to work
    like the pyee EventEmitter and tries to offer as much convenience as
    possible to the developer.
    """
    # minimize reading of the .conf
    _config_cache = None
    # class-level defaults so instances built without __init__ (tests,
    # partial constructions) keep the synchronous sender
    _sender_queue = None
    _sender_thread = None
    _sender_closing = False
    _sender_dropped = 0
    # shared by such instances; __init__ makes a lock per instance
    _send_lock = Lock()
    _registry_lock = RLock()
    _sender_dropped_logged_at = 0.0
    #: how long close() lets the sender finish draining before the socket is
    #: closed underneath it
    SENDER_CLOSE_TIMEOUT_S = 5.0
    #: Bound on _send()'s wait for a connection that went away after
    #: startup. A frame still unsent when it expires is dropped.
    SEND_RECONNECT_TIMEOUT_S = 10.0
    #: Bound on the initial wait for the first connection.
    CONNECT_WAIT_S = 10.0
    # class-level default so a test double built via __new__ (bypassing
    # __init__) still reads a real bool instead of raising AttributeError.
    _closing = False
    #: Reconnect backoff: the wait before the next attempt starts at
    #: RECONNECT_INITIAL_S, doubles after every failed attempt up to
    #: RECONNECT_MAX_S, and carries +/-RECONNECT_JITTER (a fraction) so that
    #: clients that lost the bus together do not retry in lockstep. A
    #: successful connect resets the wait to RECONNECT_INITIAL_S.
    RECONNECT_INITIAL_S = 5.0
    RECONNECT_MAX_S = 60.0
    RECONNECT_JITTER = 0.2
    # Set by on_error() when a disconnect needs a reconnect, consumed by the
    # run_forever() loop once the websocket callback has unwound.
    _reconnect_delay = None

    def __init__(self, host=None, port=None, route=None, ssl=None,
                 emitter=None, cache=False, session=None):
        config_overrides = dict(host=host, port=port, route=route, ssl=ssl)
        if cache and self._config_cache:
            config = self._config_cache
        else:
            config = load_message_bus_config(**config_overrides)
            if cache:
                MessageBusClient._config_cache = config

        self.config = MessageBusClientConf(config.host, config.port,
                                           config.route, config.ssl)
        self.emitter = emitter or ExecutorEventEmitter()
        self.client = self.create_client()
        self.retry = self.RECONNECT_INITIAL_S
        self.connected_event = Event()
        self.started_running = False
        # Optional single-writer outbound queue (``websocket.async_sender``).
        # Without it every emitter thread waits on the websocket's send lock.
        # With it emit() enqueues the serialized frame and one daemon thread
        # owns the socket: order is kept, and send errors are logged by the
        # sender thread instead of raised in the caller.
        self._sender_queue = None
        self._sender_thread = None
        self._sender_closing = False
        self._sender_dropped = 0
        self._sender_dropped_logged_at = 0.0
        if _bus_flag("OVOS_BUS_ASYNC_SENDER", "async_sender", default=False):
            self._sender_queue = _queue.Queue(maxsize=5000)
            self._sender_thread = Thread(target=self._drain_sender,
                                         name="bus-sender", daemon=True)
            self._sender_thread.start()
        # Set by close() to stop run_forever()'s reconnect loop: closing the
        # active websocket does not stop a client that is mid-backoff.
        self._closing = False
        # Serialises close() against run_forever()'s client replacement, so
        # close() cannot land between create_client() and the assignment.
        self._client_lock = Lock()
        # websocket-client < 1.1 does not lock writes unless a ping interval
        # is set; frames from concurrent emit() calls would interleave.
        self._send_lock = Lock()
        self._run_thread = None
        # Held by on(), once(), on_collect(), remove() and
        # remove_all_listeners(). Dispatch does not take it, so a handler may
        # register or remove a handler.
        self._registry_lock = RLock()
        self.wrapped_funcs = {}
        # namespace translation on emit (orthogonal, both ON by default during
        # the migration window so every migrated event travels on BOTH the
        # legacy and the ovos.* topic — any repo can flip its emit OR its listen
        # to ovos.* in any order, with no coordination):
        #  emit_legacy: emitting an ovos.* spec topic also emits the legacy one.
        #  modernize  : emitting a legacy topic also emits the ovos.* spec one.
        self._translator = NamespaceTranslator(
            modernize=_bus_flag("OVOS_BUS_MODERNIZE", "modernize", default=True),
            emit_legacy=_bus_flag("OVOS_BUS_EMIT_LEGACY", "emit_legacy", default=True))
        # escape hatch, default ON -- see the docstring above NAMESPACE_COMPAT_TWIN_KEY.
        self._wire_legacy_twins = _bus_flag(
            "OVOS_BUS_WIRE_LEGACY_TWINS", "wire_legacy_twins", default=True)
        self._handler_guards = {}        # func -> shared mirror-guard
        self._dedup_registrations = {}   # func -> [(event_name, wrapped), ...]
        # Intent-topic compat guards are keyed by the TOPIC PAIR, not by the
        # handler: ovos-workshop binds a FRESH wrapper closure per spelling, so
        # a per-handler guard never sees both frames of a dual-bound intent and
        # the handler runs twice. See on().
        self._intent_pair_guards = {}    # frozenset({canonical, suffixed}) -> guard
        if session:
            SessionManager.update(session)
        else:
            session = SessionManager.get_default_session()
        # OVOS-SESSION-2 §2.5/§6.4: this client IS the client that owns a named
        # session, so the object it was built with is the authority on it --
        # the orchestrator's registry holds no named session to look it up in.
        self.session = session
        self.session_id = session.session_id
        self.on("ovos.session.update_default",
                self.on_default_session_update)

    @staticmethod
    def build_url(host: str, port: int, route: str, ssl: bool) -> str:
        return f"{'wss' if ssl else 'ws'}://{host}:{port}{route}"

    def create_client(self) -> WebSocketApp:
        url = self.build_url(ssl=self.config.ssl,
                             host=self.config.host,
                             port=self.config.port,
                             route=self.config.route)
        return WebSocketApp(url, on_open=self.on_open, on_close=self.on_close,
                            on_error=self.on_error, on_message=self.on_message)

    def on_open(self, *args):
        """Emit "open" on the emitter and reset the reconnect backoff."""
        LOG.debug("Connected")
        self.connected_event.set()
        try:
            self.emitter.emit("open")
        except RuntimeError as e:
            LOG.debug(f'Emitter refused open event during shutdown: {e}')
            return
        self.retry = self.RECONNECT_INITIAL_S
        # No ovos.session.sync request is sent on connect (OVOS-SESSION-2
        # §2.7). emit() would stamp it with this process's config-derived
        # default session, and the orchestrator would fold that onto its
        # store (§5.1): one connect could change the deployment's default
        # lang.

    def on_close(self, *args):
        """Emit "close" on the emitter and schedule a reconnect."""
        self.connected_event.clear()
        try:
            self.emitter.emit("close")
        except RuntimeError as e:
            LOG.debug(f'Emitter refused close event during shutdown: {e}')
        # websocket-client older than 1.9.1 reports a close frame from the
        # server here only, with no on_error call.
        self._schedule_reconnect()

    def on_error(self, *args):
        """Log the error, close the websocket and schedule a reconnect."""
        if len(args) == 1:
            error = args[0]
        else:
            error = args[1]
        # websocket-client may invoke on_error with a non-exception object
        # (e.g. a websocket._abnf.ABNF control frame). That is not a
        # connection error, so the connection is kept.
        if not isinstance(error, BaseException):
            LOG.debug("ignoring non-exception websocket error callback: %r",
                      error)
            return
        self.connected_event.clear()
        if isinstance(error, WebSocketConnectionClosedException):
            LOG.warning('Could not send message because connection has closed')
        elif isinstance(error, ConnectionRefusedError):
            LOG.warning('Connection Refused. Is Messagebus Service running?')
        elif isinstance(error, ConnectionResetError):
            LOG.warning('Connection Reset. Did the Messagebus Service stop?')
        elif _is_transport_error(error):
            LOG.warning('Connection failed (%s). Is the Messagebus Service '
                        'reachable?', error)
        else:
            LOG.exception('=== %s ===', repr(error))
            try:
                self.emitter.emit('error', error)
            except RuntimeError as e:
                LOG.debug(f'Emitter refused error event during shutdown: {e}')
            except Exception as e:
                LOG.exception(f'Failed to emit error event: {e}')

        try:
            if self.client.keep_running:
                self.client.close()
        except Exception as e:
            LOG.error(f'Exception closing websocket at {self.client.url}: {e}')

        self._schedule_reconnect()

    def _schedule_reconnect(self) -> None:
        """Ask run_forever() to reconnect, once for each disconnect."""
        if self._closing or self._reconnect_delay is not None:
            return
        delay = self._next_reconnect_delay()
        LOG.warning("Message Bus Client "
                    "will reconnect in %.1f seconds.", delay)
        # The wait and the reconnect happen in run_forever()'s loop, after
        # the websocket-client callback that invoked us has unwound. A
        # reconnect from inside this callback nests one receive loop per
        # failed attempt, up to the recursion limit.
        self._reconnect_delay = delay

    def _next_reconnect_delay(self) -> float:
        """Return the wait before the next reconnect and advance the backoff."""
        base = self.retry
        self.retry = min(self.retry * 2, self.RECONNECT_MAX_S)
        if base <= 0:
            return 0.0
        jitter = self.RECONNECT_JITTER
        return base * (1 + random.uniform(-jitter, jitter))

    def _wait_before_reconnect(self, delay: float) -> None:
        """Sleep ``delay`` seconds in short slices so close() interrupts it."""
        deadline = time.monotonic() + delay
        while not self._closing:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 0.5))

    def on_message(self, *args):
        """
        Handle an incoming websocket message
        @param args:
            message (str): serialized Message
        """
        if len(args) == 1:
            message = args[0]
        else:
            message = args[1]
        message = _as_text(message)
        if message is None:
            return
        try:
            parsed_message = Message.deserialize(_maybe_decrypt(message))
        except MalformedMessage as e:
            # A malformed frame is a per-message fault: discard it and keep
            # the connection. If it propagates, on_error reconnects, and one
            # bad producer holds the client in a reconnect loop.
            LOG.warning("discarding malformed bus message: %s", e)
            return
        try:
            self._take_inbound_session(parsed_message)
        except MalformedSession as e:
            # A non-object session carrier is the same kind of fault
            # (SESSION-1 §2.5): drop the message, keep the connection.
            LOG.warning("discarding bus message with malformed session: %s", e)
            return
        # RULE 2 dedup marker: read it, then POP it before any local dispatch.
        # The marker rode the wire (a different process's RULE 2 needs it to skip
        # the twin), but once here it must not survive onto descendant frames:
        # Message.forward()/reply() deep-copy the whole context, so a handler that
        # forwards this frame's context to emit an UNRELATED suffixed intent would
        # otherwise brand that frame a twin and silently suppress its modernization.
        is_intent_twin = parsed_message.context.pop(INTENT_COMPAT_TWIN_KEY, False)
        # RULE 1 dedup marker for the namespace bridge: pop it the same way,
        # for the same reason (must not survive onto descendant frames via
        # forward()/reply()).
        is_namespace_twin = parsed_message.context.pop(NAMESPACE_COMPAT_TWIN_KEY, False)
        # The marker alone does not prove this frame is a twin. OVOS-MSG-1 §5.2
        # requires reply() to preserve "All other context keys", so a subscriber
        # too old to know the marker copies it from the frame it answers onto a
        # brand new message, which is nobody's duplicate. The marker is
        # believed only when a canonical frame for this exact twin was seen.
        # An unproven marker is ignored and the frame is delivered: the cost
        # of that is a duplicate, the cost of the other way is silence.
        if is_namespace_twin and not twin_witness_book(self).is_real_twin(parsed_message):
            LOG.debug(
                f"{parsed_message.msg_type} carries the namespace twin marker "
                f"but no canonical frame for it was seen; it was inherited, "
                f"delivering the frame")
            is_namespace_twin = False
        elif not is_namespace_twin:
            twin_witness_book(self).witness(self._translator, parsed_message)
        # The 'message' firehose is the raw wire-capture stream a modern
        # receiver's wildcard/logging listeners see. A marked NAMESPACE or
        # INTENT twin is the SAME logical dispatch as the canonical frame
        # that preceded it on the wire -- firing the firehose for it too
        # would double-count every migrated topic for any modern listener
        # bound to it, breaking the one-frame-per-logical-emit invariant
        # conformance captures (ovoscope/busmon) rely on. An old client has
        # no notion of "twin" and legitimately sees both raw frames off the
        # wire -- that asymmetry is inherent to wire visibility. The intent
        # twin still needs its own direct dispatch below (a listener bound
        # to the suffixed spelling is only ever served from this frame, RULE
        # 2 does not translate canonical -> suffixed) -- only the firehose
        # double-count is what this gate closes.
        # namespace migration bridge: also dispatch the counterpart topic(s) to
        # LOCAL listeners so a handler on either namespace receives the event
        # (consumers dedupe via the on() mirror-guard). This is a listener-delivery
        # convenience, not a second logical bus message: the counterpart is NOT put
        # back on the wire and does NOT re-fire the 'message' firehose, so one
        # logical emit yields exactly one captured message. The mirrored payload is
        # reshaped into the counterpart topic's shape (identity for payload-compatible
        # renames, a per-topic transform for shape-changing ones).
        #
        # Every counterpart is built BEFORE ``parsed_message`` is dispatched. The
        # default ExecutorEventEmitter runs handlers concurrently and handlers may
        # mutate Message data/context, so deep-copying the original context inside
        # ``Message.forward`` after dispatch can race a handler and raise
        # ``RuntimeError: dictionary changed size during iteration``, which
        # websocket-client then treats as a transport failure.
        counterparts = []
        if not is_namespace_twin:
            for topic in self._translator.counterpart_topics(parsed_message.msg_type):
                translated = self._translator.translate_payload(
                    from_topic=parsed_message.msg_type, to_topic=topic,
                    data=parsed_message.data)
                counterparts.append((topic, _verbatim_copy(parsed_message, topic, translated)))

        try:
            if not is_namespace_twin and not is_intent_twin:
                self.emitter.emit('message', message)
            if not is_namespace_twin:
                self.emitter.emit(parsed_message.msg_type, parsed_message)
                for topic, counterpart in counterparts:
                    self.emitter.emit(topic, counterpart)
            # else: a marked namespace twin is a REAL second wire frame that only
            # exists to reach an old pre-spec-tools client with no translator of
            # its own. A modern receiver already got both spellings delivered
            # locally from the canonical frame this twin follows (the loop
            # above), so re-running direct dispatch and/or the counterpart loop
            # for the twin itself would deliver both spellings a SECOND time.
            self._modernize_intent_topic(parsed_message, is_twin=is_intent_twin)
        except RuntimeError as e:
            LOG.debug(f'Emitter refused message dispatch during shutdown: {e}')

    # ------------------------------------------------------------------
    # legacy intent-topic bridge -- RULE 2 (receive)
    # ------------------------------------------------------------------

    def _modernize_intent_topic(self, message: Message, is_twin: bool = False):
        """Dispatch the canonical spelling of a suffixed intent frame.

        RULE 2. A suffixed frame WITHOUT the twin marker came from an emitter
        old enough to still put the authoring-file extension on the wire, so
        nothing canonical was sent alongside it and a spec-pure handler in this
        process would never hear the intent. A frame WITH the marker was
        already accompanied by its canonical twin, which this client dispatched
        on arrival, so modernizing it again would run the handler twice.

        ``is_twin`` carries the marker decision made in :meth:`on_message`, which
        pops the marker off the context before dispatch so it cannot leak onto
        descendant frames. The marker is therefore never read from ``context``
        here — only the popped value is trusted.

        The canonical copy stays local: it is never put back on the wire, so
        the broadcast server has nothing to echo.
        """
        if not self._translator.modernize:
            return
        if is_twin:
            return
        if not is_intent_topic(message.msg_type):
            return
        canonical = canonical_intent_topic(message.msg_type)
        if canonical == message.msg_type:
            return
        self.emitter.emit(canonical, _verbatim_copy(message, canonical))

    def _own_session(self) -> Session:
        """The session this client stamps on a message that carries none.

        The default session is read live from the store. A named session is
        client-owned (OVOS-SESSION-2 §2.5, §6.4), so the object this client
        was constructed with is the authority.
        """
        if self.session_id == DEFAULT_SESSION_ID:
            return SessionManager.get_default_session()
        return self.session or Session(self.session_id)

    def _take_inbound_session(self, message: Message):
        """Check an arriving message's session carrier. Nothing else.

        A transport receive point MUST NOT interpret or mutate
        ``context.session`` (OVOS-SESSION-2 §2.6, §6.1), so this builds no
        ``Session`` and does not touch the store. A malformed carrier MUST
        make the consumer drop the Message (SESSION-1 §2.5).

        @raises MalformedSession: the message carries a non-object session
        """
        session_carrier(message)

    def on_default_session_update(self, message):
        new_session = message.data["session_data"]
        sess = Session.deserialize(new_session)
        # the payload carries session_id == "default", which is the key the
        # store updates the default session by
        SessionManager.update(sess)
        LOG.debug("synced default_session")

    def emit(self, message: Message):
        """Send a message on the websocket.

        A message with no ``session`` in its context gets this client's own.
        """
        if "session" not in message.context:
            message.context["session"] = self._own_session().serialize()

        # a single logical emit puts exactly ONE message on the wire. The
        # namespace counterpart is bridged to listeners on the RECEIVE side
        # (see on_message) in every process, so both namespaces are delivered
        # without a second wire copy that the broadcast server would echo back
        # and double in the capture firehose.
        self._send(message)
        # ... with TWO exceptions: the legacy intent twin and the legacy
        # namespace twin, which must reach a process whose bus-client is too
        # old to bridge anything. Both go after the canonical dispatch, so a
        # receiver that bridges both spellings sees the canonical one first
        # and drops the twin as the duplicate.
        self._send_legacy_intent_twin(message)
        self._send_legacy_namespace_twin(message)

    def _send_legacy_intent_twin(self, message: Message):
        """Put the ``.intent``-suffixed twin of an intent dispatch on the wire.

        RULE 1, and the primary compat path. An outdated standalone skill
        container runs an old bus-client and an old workshop: it holds no
        bridge of its own and listens only on the suffixed topic, so nothing
        but a real wire frame reaches it. The twin carries the same payload and
        context plus :data:`INTENT_COMPAT_TWIN_KEY`, which tells a receiver
        that does understand the bridge that the canonical frame is already on
        its way.

        Every canonical intent dispatch is twinned. Which listeners exist in
        which process is unknowable from here, and a twin nobody listens to is
        a few ignored bytes. An already-suffixed dispatch is never twinned, so
        the mirror cannot cascade.
        """
        twin = _compute_legacy_intent_twin(message, self._translator)
        if twin is not None:
            self._send(twin)

    def _send_legacy_namespace_twin(self, message: Message):
        """Put the legacy-spelled twin of a canonical namespace emit on the wire.

        RULE 1 of the namespace bridge (see the module comment above
        :data:`NAMESPACE_COMPAT_TWIN_KEY`). Only the forward direction --
        canonical (``ovos.*``) emit gets a real legacy twin -- is handled
        here; a legacy emit's canonical counterpart is already delivered to
        local listeners on the RECEIVE side (see on_message), exactly as the
        intent bridge's RULE 2 handles its own reverse direction, so it is
        not twinned onto the wire a second time.

        An already-legacy emit, or a topic outside :data:`MIGRATION_MAP` /
        the computed ``<skill_id>:stop`` pattern, produces no counterpart and
        is left untouched -- including intent topics, which are twinned by
        :meth:`_send_legacy_intent_twin` instead.
        """
        twin = _compute_legacy_namespace_twin(
            message, self._translator, self._wire_legacy_twins)
        if twin is not None:
            self._send(twin)

    def _await_connection(self, message: Message) -> bool:
        """Wait a bounded time for the connection before sending.

        ``False`` means the frame must be dropped. Skills call ``emit()``
        unguarded, so a client that has run never raises here.

        The closing flag is polled: ``close()`` clears ``connected_event``,
        and ``clear()`` does not wake a thread parked in ``wait()``.
        """
        deadline = time.monotonic() + self.CONNECT_WAIT_S
        raised = False
        while True:
            if self._closing:
                LOG.warning(f"bus client is closing; "
                            f"dropping {message.msg_type}")
                return False
            if self.connected_event.wait(0.05):
                return True
            if time.monotonic() >= deadline:
                if not raised:
                    # a client that never ran is a programming error, not a
                    # dead connection
                    if not self.started_running:
                        raise ValueError('You must execute run_forever() '
                                         'before emitting messages')
                    raised = True
                    deadline = (time.monotonic()
                                + self.SEND_RECONNECT_TIMEOUT_S)
                    continue
                LOG.warning(f"bus client did not reconnect; "
                            f"dropping {message.msg_type}")
                return False

    def _send(self, message: Message):
        """Serialize and send a single message over the websocket."""
        if not self.connected_event.is_set():
            if not self._await_connection(message):
                return

        if hasattr(message, 'serialize'):
            msg = message.serialize()
        else:
            msg = json_dumps(message.__dict__)
        msg = _maybe_encrypt(msg)
        # one read: close() nulls the attribute from another thread, and
        # unblocking a parked _send() is exactly when that races
        queue = self._sender_queue
        if queue is not None:
            if self._sender_closing:
                LOG.warning(f"bus client is closing; dropping {message.msg_type}")
                return
            try:
                # non-blocking: a stuck socket drops frames, it never parks
                # the caller
                queue.put_nowait((msg, message.msg_type))
            except _queue.Full:
                self._sender_dropped += 1
                now = time.monotonic()
                if now - self._sender_dropped_logged_at >= 1.0:
                    self._sender_dropped_logged_at = now
                    LOG.error(f"outbound bus queue full; dropping "
                              f"{message.msg_type} ({self._sender_dropped} "
                              f"dropped total)")
            return
        try:
            with self._send_lock:
                self.client.send(msg)
        except WebSocketConnectionClosedException:
            LOG.warning(f'Could not send {message.msg_type} message because connection '
                        'has been closed')
        except Exception as e:
            LOG.exception(f"failed to emit message {message.msg_type} with len {len(msg)}")

    _SENDER_STOP = object()

    def _drain_sender(self):
        """Single-writer loop for the optional async sender.

        Send failures are logged per frame and never kill the thread. The
        queue is held in a local, because close() clears the attribute.
        task_done() is called after the socket write, which is what flush()
        waits on.
        """
        q = self._sender_queue
        while True:
            item = q.get()
            try:
                if item is self._SENDER_STOP:
                    return
                msg, msg_type = item
                try:
                    self.connected_event.wait(10)
                    self.client.send(msg)
                except WebSocketConnectionClosedException:
                    LOG.warning(f'Could not send {msg_type} message because '
                                'connection has been closed')
                except Exception:
                    LOG.exception(f"failed to emit message {msg_type} "
                                  f"with len {len(msg)}")
            finally:
                q.task_done()

    def flush(self, timeout: float = 5.0) -> bool:
        """Block until queued outbound frames completed their socket write.

        Returns True when every frame was written (or failed) within
        ``timeout``, and at once for the default synchronous sender.
        """
        q = self._sender_queue
        if q is None:
            return True
        deadline = time.monotonic() + timeout
        with q.all_tasks_done:
            while q.unfinished_tasks:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                q.all_tasks_done.wait(remaining)
        return True

    def collect_responses(self, message: Message,
                          min_timeout: Union[int, float] = 0.2,
                          max_timeout: Union[int, float] = 3.0,
                          direct_return_func: Callable[[Message], Any] =
                          lambda msg: False) -> List[Message]:
        """
        Send ``message`` and return the responses of every handler registered
        with :meth:`on_collect`. See :class:`MessageCollector` for the
        timeouts and ``direct_return_func``.
        """
        return MessageCollector(self, message, min_timeout, max_timeout,
                                direct_return_func).collect()

    def on_collect(self, event_name: str,
                   func: Callable[[CollectionMessage], Any],
                   timeout: Union[int, float] = 2):
        """
        Register a handler for a collect_responses call.

        Each request is acknowledged at once with a ``.handling`` message that
        promises a response within ``timeout`` seconds. ``func`` gets a
        :class:`CollectionMessage` and must emit its ``success()`` or
        ``failure()``.
        """

        with self._registry_lock:
            # a repeat registration replaces the collector, as on() does
            if (event_name, func) in self.wrapped_funcs:
                self.remove(event_name, func)

            # One wrapper serves both spellings of a migrated topic, so the
            # per-handler mirror guard of on() runs the collector once.
            counterpart = namespace_counterpart(event_name)
            wrapper = self.wrapped_funcs.get((counterpart, func))
            if wrapper is None:
                def wrapper(msg):
                    collect_id = msg.context['__collect_id__']
                    handler_id = str(uuid4())
                    acknowledge = msg.reply(msg.msg_type + '.handling',
                                            data={'query': collect_id,
                                                  'handler': handler_id,
                                                  'timeout': wrapper.timeout})
                    self.emit(acknowledge)
                    func(CollectionMessage.from_message(msg, handler_id, collect_id))
            wrapper.timeout = timeout
            self.wrapped_funcs[(event_name, func)] = wrapper
            self.on(event_name, wrapper)

    def wait_for_message(self, message_type: str,
                         timeout: Union[int, float] = 3.0) -> Optional[Message]:
        """Return the next ``message_type`` message, or None after ``timeout`` seconds."""
        return MessageWaiter(self, message_type).wait(timeout)

    def wait_for_response(self, message: Message,
                          reply_type: Optional[Union[str, List[str]]] = None,
                          timeout: Union[float, int] = 3.0) -> \
            Optional[Message]:
        """
        Send a message and return its response, or None after ``timeout``
        seconds.

        ``reply_type`` is the message type, or list of types, to wait for.
        The default is "<message.msg_type>.response".
        """
        message_type = None
        if isinstance(reply_type, list):
            message_type = reply_type
        elif isinstance(reply_type, str):
            message_type = [reply_type]
        elif reply_type is None:
            message_type = [message.msg_type + '.response']
        waiter = MessageWaiter(self, message_type)
        self.emit(message)
        if self._sender_queue is not None:
            # With the async sender emit() only enqueues, so wait for the
            # socket write first: a request still in the queue is not a
            # request with no answer.
            if not self.flush(timeout):
                LOG.warning(f"{message.msg_type} was still queued for the "
                            f"outbound sender after {timeout}s; the peer "
                            f"may never have seen it")
        return waiter.wait(timeout)

    def on(self, event_name: str, func: Callable[[Message], Any]):
        """Call ``func`` with every ``event_name`` message."""
        with self._registry_lock:
            # Topics that participate in the namespace migration are wrapped with the
            # shared mirror-guard so a handler subscribed to BOTH the legacy and the
            # ovos.* topic runs once (the migration window's mirror is dropped).
            # Everything else registers straight through.
            guard = self._mirror_guard_for(event_name, func)
            if guard is not None:
                # Re-registering the SAME (event_name, func) pair used to be
                # harmless: pyee's EventEmitter keys its listener OrderedDict by
                # the handler object, so an equal bound method collapsed onto
                # the same slot instead of firing twice. Minting a fresh
                # ``wrapped`` closure on every call broke that -- pyee saw a new,
                # distinct object each time and fired both. Reuse the existing
                # wrapper for this exact (event_name, func) pair so
                # re-registering it re-adds the SAME closure pyee already knows,
                # restoring the original idempotent-registration behaviour.
                existing = self._dedup_registrations.get(func, [])
                for ev, wrapped in existing:
                    if ev == event_name:
                        self.emitter.on(event_name, wrapped)
                        return

                def wrapped(message=None):
                    if guard(message):
                        return
                    return func(message)

                self.emitter.on(event_name, wrapped)
                self._dedup_registrations.setdefault(func, []).append((event_name, wrapped))
                return
            self.emitter.on(event_name, func)

    def _mirror_guard_for(self, event_name: str, func: Callable) -> Optional[Callable]:
        """The mirror guard a registration on ``event_name`` must wrap with.

        Two bridges deliver one logical event twice, and each needs a different
        guard SCOPE:

        - **namespace migration** (legacy ↔ ``ovos.*``): the guard is per
          HANDLER, shared across that handler's registrations, so its legacy
          ``on()`` and its ``ovos.*`` ``on()`` dedupe against each other.
        - **intent-topic compat** (canonical ↔ ``.intent``-suffixed): the guard
          is per TOPIC PAIR, shared by every registration on either spelling.

        The intent guard cannot be keyed by handler. ``ovos-workshop`` 9.3.2a1+
        binds the same skill method to both spellings through a FRESH wrapper
        closure per binding, so the two registrations are two distinct ``func``
        objects and a per-handler guard would hand each its own private state —
        the canonical frame runs one closure, the twin runs the other, and the
        skill handler fires twice for a single dispatch. Keying on the pair
        collapses them.

        Sharing one guard across different handlers on the SAME spelling is
        safe: the guard suppresses only a counterpart re-delivery, never a
        repeat on the same topic, so two independent handlers on the canonical
        topic each still run once per dispatch.

        Sharing it across different handlers on DIFFERENT spellings is not
        free. A client holding handler A on one spelling and an unrelated
        handler B on the other starves B: A's frame arms the guard, and the
        frame B waits for is dropped as the mirror. It works in both
        directions, and it is reachable: ``ovos-workshop`` <= 9.3.1 binds only
        the suffixed spelling and >= 9.3.11a2 only the canonical one, so a test
        harness or observer that listens on the other spelling on the SAME
        client (or the same FakeBus) silences that skill. Such an observer must
        listen on ``'message'``, which the guard does not wrap, or use its own
        client.

        This is accepted. The alternative, a per-handler guard, brings back the
        double dispatch for ``ovos-workshop`` 9.3.2a1 to 9.3.11a1, which binds
        one skill method to both spellings through two unrelated wrapper
        closures that no receive-side key can tie together. See
        test_intent_legacy_reemit.TestPairGuardStarvesAHandlerOnTheOtherSpelling.
        """
        counterpart = intent_topic_counterpart(event_name)
        if counterpart is not None:
            pair_key = frozenset({event_name, counterpart})
            guard = self._intent_pair_guards.get(pair_key)
            if guard is None:
                guard = self._translator.new_mirror_guard()
                self._intent_pair_guards[pair_key] = guard
            return guard
        if self._translator.is_migrated(event_name):
            guard = self._handler_guards.get(func)
            if guard is None:
                guard = self._translator.new_mirror_guard()
                self._handler_guards[func] = guard
            return guard
        return None

    def once(self, event_name: str, func: Callable[[Message], Any]):
        """Call ``func`` with the next ``event_name`` message only."""
        with self._registry_lock:
            # Route once() through the same guard-selection as on() (see
            # _mirror_guard_for): a handler that hears both spellings of a
            # mirrored dispatch via once() must still fire exactly once, not
            # twice.
            guard = self._mirror_guard_for(event_name, func)
            if guard is not None:
                existing = self._dedup_registrations.get(func, [])
                for ev, wrapped in existing:
                    if ev == event_name:
                        # A once() re-registration of a still-pending
                        # (event_name, func) pair reuses the SAME wrapper
                        # pyee already knows -- same rationale as on()'s
                        # reuse branch.
                        self.emitter.once(event_name, wrapped)
                        return

                def wrapped(message=None):
                    # pyee's once() already removes this closure from the
                    # emitter the instant it fires (whether or not the guard
                    # below goes on to suppress the call), so drop our own
                    # bookkeeping for it here too -- otherwise a later on()/
                    # once() for this (event_name, func) pair would try to
                    # reuse a wrapper pyee no longer holds.
                    self._forget_dedup_entry(func, event_name, wrapped)
                    if guard(message):
                        return
                    return func(message)

                self.emitter.once(event_name, wrapped)
                self._dedup_registrations.setdefault(func, []).append((event_name, wrapped))
                return
            self.emitter.once(event_name, func)

    def _forget_dedup_entry(self, func, event_name, wrapped):
        """Drop one wrapper's bookkeeping after pyee auto-removes it (once()).

        Mirrors the cleanup ``remove()`` does for an explicit teardown, so a
        fired once() registration leaves no stale entry for a later on()/
        once() call on the same (event_name, func) pair to (mis)reuse.
        """
        with self._registry_lock:
            regs = self._dedup_registrations.get(func)
            if not regs:
                return
            try:
                regs.remove((event_name, wrapped))
            except ValueError:
                return
            if not regs:
                self._dedup_registrations.pop(func, None)
                self._handler_guards.pop(func, None)
            self._release_intent_pair_guard(event_name)

    def remove(self, event_name: str, func: Callable[[Message], Any]):
        """Remove a callback registered with on(), once() or on_collect()."""
        with self._registry_lock:
            # on_collect() registers a collector wrapper per (topic, func) in
            # wrapped_funcs; resolve it so a migrated on_collect() subscription is
            # also torn down at the dedup layer (whose registration is keyed by the
            # collector wrapper, not the public func).
            target = self.wrapped_funcs.get((event_name, func), func)
            regs = self._dedup_registrations.get(target)
            # A handler on a migrated topic is also a key here: only a registration
            # for this event_name is a dedup removal, anything else is a plain one.
            if regs and any(ev == event_name for ev, _ in regs):
                for ev, wrapped in [r for r in regs if r[0] == event_name]:
                    self._remove_normal(ev, wrapped)
                    try:
                        regs.remove((ev, wrapped))
                    except ValueError:  # a second thread removed it
                        pass
                if not regs:
                    self._dedup_registrations.pop(target, None)
                    self._handler_guards.pop(target, None)
                if target is not func:
                    self.wrapped_funcs.pop((event_name, func), None)
                self._release_intent_pair_guard(event_name)
            elif (event_name, func) in self.wrapped_funcs and not regs:
                self._remove_wrapped(event_name, func)
            else:
                self._remove_normal(event_name, func)

    def _release_intent_pair_guard(self, event_name: str):
        """Drop the pair guard once nothing is registered on either spelling.

        The guard is keyed by topic pair rather than by handler, so no single
        handler's teardown owns it. It is released when the LAST registration
        on either spelling goes away — otherwise a client that churns through
        intent subscriptions accumulates one dead guard per intent it ever saw.
        """
        counterpart = intent_topic_counterpart(event_name)
        if counterpart is None:
            return
        pair_key = frozenset({event_name, counterpart})
        for regs in self._dedup_registrations.values():
            if any(ev in pair_key for ev, _ in regs):
                return
        self._intent_pair_guards.pop(pair_key, None)

    def _remove_wrapped(self, event_name, external_func):
        """Remove the collector wrapper of this topic and handler."""

        wrapper = self.wrapped_funcs.pop((event_name, external_func), None)
        if wrapper is not None:
            self._remove_normal(event_name, wrapper)

    def _remove_normal(self, event_name, func):
        try:
            if event_name not in self.emitter._events:
                LOG.debug("Not able to find '%s'", event_name)
            self.emitter.remove_listener(event_name, func)
        except (ValueError, KeyError):
            LOG.warning('Failed to remove event %s: %s',
                        event_name, str(func))
            if event_name not in self.emitter._events:
                LOG.debug("Not able to find '%s'", event_name)

    def remove_all_listeners(self, event_name: str):
        with self._registry_lock:
            if event_name is None:
                raise ValueError
            self.emitter.remove_all_listeners(event_name)
            for key in [k for k in list(self.wrapped_funcs) if k[0] == event_name]:
                self.wrapped_funcs.pop(key, None)
            for func, regs in list(self._dedup_registrations.items()):
                for ev, wrapped in [r for r in regs if r[0] == event_name]:
                    self._forget_dedup_entry(func, ev, wrapped)

    def run_forever(self):
        """
        Run the websocket receive loop until close() is called.

        After each disconnect this loop waits out the backoff, emits
        ``reconnecting`` and starts a fresh websocket, on this same thread.
        """
        self.started_running = True
        while True:
            self._reconnect_delay = None
            # Without the wsaccel extension, websocket-client validates UTF-8
            # one byte at a time in pure Python, which holds the GIL for most
            # of the receive thread's time. Frames arrive as bytes instead,
            # and on_message decodes them in C.
            self.client.run_forever(skip_utf8_validation=True)
            delay = self._reconnect_delay
            if self._closing or delay is None:
                return
            self._wait_before_reconnect(delay)
            if self._closing:
                return
            try:
                self.emitter.emit('reconnecting')
            except RuntimeError as e:
                LOG.debug(f'Emitter refused reconnecting event during shutdown: {e}')
                return
            replacement = self.create_client()
            # Publish the replacement only if close() has not run while it was
            # being built. close() closed the websocket this loop was holding,
            # which is no longer the one about to start, so the check and the
            # assignment have to be atomic against it.
            with self._client_lock:
                closing = self._closing
                if not closing:
                    self.client = replacement
            if closing:
                try:
                    replacement.close()
                except Exception as e:
                    LOG.debug(f'Exception closing superseded websocket: {e}')
                return

    def close(self):
        """Close the websocket connection and stop the reconnect loop."""
        with self._client_lock:
            self._closing = True
            client = self.client
        sender = self._sender_thread
        queue = self._sender_queue
        if sender is not None and queue is not None:
            # Stop admitting first, so nothing new joins the queue behind the
            # sentinel while we are draining.
            self._sender_closing = True
            try:
                # The sentinel goes to the BACK of the queue, so joining the
                # sender is the drain.
                queue.put_nowait(self._SENDER_STOP)
            except _queue.Full:
                LOG.warning("outbound bus queue still full at close(); "
                            "sender thread will not be stopped explicitly")
            # The socket must stay open while the sender still owns frames:
            # closing it underneath a blocked write means the next queued
            # frame is written to a closed socket and silently dropped.
            sender.join(timeout=self.SENDER_CLOSE_TIMEOUT_S)
            if sender.is_alive():
                LOG.warning(
                    "bus sender still draining after %.1fs; closing the socket "
                    "anyway, queued frames may be lost",
                    self.SENDER_CLOSE_TIMEOUT_S)
            # the drain loop keeps a local queue reference, so clearing the
            # attributes is safe even if the thread is still finishing
            self._sender_thread = None
            self._sender_queue = None
        # the client read under the lock above, so a replacement installed
        # between then and now cannot leave this closing the wrong websocket
        client.close()
        self.connected_event.clear()
        if self._run_thread is not None:
            self._run_thread.join(timeout=2)
            self._run_thread = None
        # Shut the emitter down LAST, so the 'close'/'error' events of this
        # disconnect are still delivered. Left running, ExecutorEventEmitter
        # raises "cannot schedule new futures after interpreter shutdown".
        if hasattr(self.emitter, "shutdown"):
            self.emitter.shutdown(wait=False)

    def run_in_thread(self):
        """Launches the run_forever in a separate daemon thread."""
        # Reset BEFORE the thread starts: a reset inside run_forever() would
        # undo a close() that lands before the thread gets there.
        self._closing = False
        t = Thread(target=self.run_forever)
        # daemon, so an embedder that forgets to close() is not blocked at
        # interpreter exit
        t.daemon = True
        t.start()
        self._run_thread = t
        return t


class GUIWebsocketClient(MessageBusClient):

    def __init__(self, host=None, port=None, route=None, ssl=None,
                 emitter=None, cache=False, client_name="ovos-gui-client"):
        self.gui_id = f"{client_name}_{getpid()}"
        config_overrides = dict(host=host, port=port, route=route, ssl=ssl)
        config = load_gui_message_bus_config(**config_overrides)
        super().__init__(host=config.host, port=config.port, route=config.route,
                         ssl=config.ssl, emitter=emitter, cache=cache)

    def emit(self, message: GUIMessage):
        """Send a message on the GUI websocket."""
        if not self.connected_event.is_set():
            if not self._await_connection(message):
                return

        try:
            if hasattr(message, 'serialize'):
                msg = _maybe_encrypt(message.serialize())
            else:
                msg = _maybe_encrypt(json_dumps(message.__dict__))
            with self._send_lock:
                self.client.send(msg)
        except WebSocketConnectionClosedException:
            LOG.warning('Could not send %s message because connection '
                        'has been closed', message.msg_type)

    def on_open(self, *args):
        super().on_open(*args)
        self.emit(GUIMessage("mycroft.gui.connected",
                             gui_id=self.gui_id))

    def on_message(self, *args):
        """
        Handle an incoming websocket message
        @param args:
            message (str): serialized Message
        """
        if len(args) == 1:
            message = args[0]
        else:
            message = args[1]
        message = _as_text(message)
        if message is None:
            return

        self.emitter.emit('message', message)

        try:
            parsed_message = GUIMessage.deserialize(_maybe_decrypt(message))
        except MalformedMessage as e:
            LOG.warning("discarding malformed GUI message: %s", e)
            return
        self.emitter.emit(parsed_message.msg_type, parsed_message)
