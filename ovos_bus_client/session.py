import copy
import enum
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from threading import Event, RLock
from typing import Optional, List, Tuple, Union, Iterable, Dict, Any
from uuid import uuid4

from ovos_config.config import Configuration
from ovos_utils.log import LOG, log_deprecation
from ovos_spec_tools import standardize_lang
from ovos_spec_tools.context import resolve_key
from ovos_spec_tools.session import (Session as _SpecSession,
                                     SessionManager as _SpecSessionManager,
                                     DEFAULT_CONVERSE_HANDLERS_CAP,
                                     DEFAULT_SESSION_ID,
                                     MalformedSession,
                                     SESSION1_REGISTERED_FIELDS,
                                     resolve_session_id)
from ovos_bus_client.message import dig_for_message, Message
from ovos_bus_client.version import VERSION_MAJOR

# Deprecations are removed at the next major bump. Derive the version from
# version.py so the warning text can never drift out of date.
_NEXT_MAJOR_VERSION = f"{VERSION_MAJOR + 1}.0.0"

# The bus overrides below are grafted ONTO the spec-tools registry class (see
# _BusSessionManagerMixin), so by the time they run ``SessionManager.get`` /
# ``.update`` already resolve to the overrides. The registry's own
# implementations are stashed on the class the first time this module is
# imported and read back from there afterwards -- binding them straight off the
# class would capture the overrides on a re-import and recurse forever.
if not hasattr(_SpecSessionManager, "_pre_graft"):
    _SpecSessionManager._pre_graft = {"get": _SpecSessionManager.get.__func__,
                                      "update": _SpecSessionManager.update.__func__}
_spec_get = _SpecSessionManager._pre_graft["get"]
_spec_update = _SpecSessionManager._pre_graft["update"]

# ovos-spec-tools implements only the spec; every public-API compatibility
# shim for a pre-spec topic lives here instead. ``ovos.session.sync`` and
# ``ovos.session.update_default`` are not OVOS-SESSION-2 topics (no
# SpecMessage enum member is minted for a topic that isn't in a spec), so
# they are local string constants, not spec-tools imports. Removed at
# _NEXT_MAJOR_VERSION.
LEGACY_SESSION_SYNC = "ovos.session.sync"
LEGACY_SESSION_UPDATE_DEFAULT = "ovos.session.update_default"


def session_carrier(message) -> Dict[str, Any]:
    """The raw session carrier off a Message, as it arrived.

    An absent ``session`` and an explicit ``null`` give ``{}`` (SESSION-1
    §2.1).

    @raises MalformedSession: the carrier is present but not an object (§2.5)
    """
    carrier = (getattr(message, "context", None) or {}).get("session")
    if carrier is None:
        return {}
    if not isinstance(carrier, dict):
        raise MalformedSession("session must be a JSON object (§2.5)")
    return carrier


_LEGACY_LOCATION_KEYS = ("city", "coordinate", "timezone")


def _normalize_location_input(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Translate the legacy nested ``location`` shape to the §3.5 flat one.

    The nested mycroft.conf shape (``city``/``coordinate``/``timezone``) is
    translated to ``{lat, lon, tz}`` with a deprecation warning. A value
    that has any of ``lat``/``lon``/``tz`` is returned as given: the parent
    class validates those keys.
    """
    if not isinstance(raw, dict) or not raw:
        return None
    if any(k in raw for k in _LEGACY_LOCATION_KEYS) and not any(
            k in raw for k in ("lat", "lon", "tz")):
        log_deprecation(
            "the nested mycroft.conf 'location' shape (city/coordinate/"
            "timezone) on session.location is deprecated; producers must "
            "emit the OVOS-SESSION-1 §3.5 {lat, lon, tz} shape instead",
            _NEXT_MAJOR_VERSION)
        coordinate = raw.get("coordinate", {}) or {}
        timezone = raw.get("timezone", {}) or {}
        legacy: Dict[str, Any] = {}
        if "latitude" in coordinate:
            legacy["lat"] = coordinate["latitude"]
        if "longitude" in coordinate:
            legacy["lon"] = coordinate["longitude"]
        if "code" in timezone:
            legacy["tz"] = timezone["code"]
        return legacy
    return raw


def _timezone_block(tz_code: str) -> Optional[Dict[str, Any]]:
    """Build a legacy ``timezone`` block that agrees with ``tz_code``.

    ``name``, ``offset`` and ``dstOffset`` are derived from the code through
    ``zoneinfo`` at the current instant, not copied from the configuration of
    the reading box. ``offset`` is the standard offset and ``dstOffset`` the
    daylight amount, both in milliseconds. ``name`` is the abbreviation
    (``WEST``).

    Returns ``None`` when the code is not a zone this system knows.
    """
    try:
        zone = ZoneInfo(tz_code)
    except Exception:  # unknown zone, or no tz database on this system
        return None
    now = datetime.now(zone)
    dst = now.dst() or timedelta(0)
    return {
        "code": tz_code,
        "name": now.tzname(),
        "offset": int((now.utcoffset() - dst).total_seconds() * 1000),
        "dstOffset": int(dst.total_seconds() * 1000),
    }


def _configured_location() -> Dict[str, Any]:
    """Project the deployment-configured location into the §3.5 flat shape.

    ``location`` is a client-owned field (OVOS-SESSION-1 §3.5), and an
    omitted one resolves against the configuration of each consumer (§2.1).
    The session origin declares its configured value, so that a HiveMind
    master does not replace it with its own.

    Only ``lat``, ``lon`` and ``tz`` are read from the nested mycroft.conf
    block. A non-numeric coordinate is dropped. Returns ``{}`` when the
    deployment configures no location.
    """
    cfg = Configuration().get("location", {}) or {}
    if not isinstance(cfg, dict):
        return {}
    coordinate = cfg.get("coordinate", {}) or {}
    timezone = cfg.get("timezone", {}) or {}
    location: Dict[str, Any] = {}
    for key, raw in (("lat", coordinate.get("latitude")),
                     ("lon", coordinate.get("longitude"))):
        try:
            location[key] = float(raw)
        except (TypeError, ValueError):
            continue
    code = timezone.get("code")
    if isinstance(code, str) and code:
        location["tz"] = code
    return location


def _get_default_lang() -> str:
    """Read the runtime-configured default lang."""
    return Configuration().get("lang", "en-us")

# The canonical parent stores an empty list/dict field as ``None`` (SESSION-1
# §2.1 omit-when-empty); these fields are folded back to ``[]`` / ``{}`` after
# construction so ``x in session.<field>`` never raises ``TypeError``. Scalar
# fields and the single-object ``response_mode`` stay ``None`` and are
# intentionally excluded.
_CANONICAL_LIST_FIELDS = (
    "secondary_langs",
    "pipeline",
    "blacklisted_skills",
    "blacklisted_intents",
    "blacklisted_pipelines",
    "audio_transformers",
    "utterance_transformers",
    "metadata_transformers",
    "intent_transformers",
    "dialog_transformers",
    "tts_transformers",
    "blacklisted_audio_transformers",
    "blacklisted_utterance_transformers",
    "blacklisted_metadata_transformers",
    "blacklisted_intent_transformers",
    "blacklisted_dialog_transformers",
    "blacklisted_tts_transformers",
    "fallback_handlers",
    "active_handlers",
    "converse_handlers",
)
_CANONICAL_DICT_FIELDS = (
    "intent_context",
    "location",
)

# Module-level because ``update_from`` swaps a session's ``__dict__``, which
# would replace a per-instance lock and silently split the mutual exclusion.
_CONTEXT_LOCK = RLock()


def _adapt_entity_type(key: str) -> str:
    """Project an OVOS-CONTEXT-1 key to the adapt ``entity_type`` spelling.

    A skill registers an adapt keyword under ``alphanumeric_skill_id + name``
    (ovos-workshop ``OVOSSkill.alphanumeric_skill_id``, every non-alphanumeric
    character replaced by ``_``), so a private entry ``<skill_id>:<name>`` is
    read back by the adapt engine under that concatenation. This direction of
    the munging is deterministic and total; the reverse is not, because the
    concatenation has no separator and the mapping is lossy.

    A bare (shared, §3) key is its own adapt spelling. A sub-key that already
    starts with the munged owner is left alone: an emitter that predates
    OVOS-CONTEXT-1 sends the munged spelling as the key itself, and prefixing
    it a second time would name a keyword no skill registered.
    """
    if ":" not in key:
        return key
    owner, sub = key.split(":", 1)
    munged = ''.join(c if c.isalnum() else '_' for c in owner)
    if sub.startswith(munged):
        return sub
    return munged + sub


class UtteranceState(str, enum.Enum):
    INTENT = "intent"  # includes converse
    RESPONSE = "response"


class _UtteranceStatesView(dict):
    """Write-through back-compat view of the structured ``response_mode``.

    Legacy callers across the ecosystem treated ``Session.utterance_states`` as a
    plain mutable ``{skill_id: UtteranceState}`` dict, e.g.
    ``session.utterance_states[skill_id] = UtteranceState.RESPONSE`` to put a skill
    in response state, or ``del session.utterance_states[skill_id]`` to clear it.

    The canonical store is now the single-holder ``response_mode`` window
    (OVOS-CONVERSE-1 §2.2). This view is seeded with the current projection so
    reads behave exactly like the old dict, and in-place mutations are forwarded
    to the owning session's ``enable_response_mode`` / ``disable_response_mode``
    so they are not silently lost.
    """

    def __init__(self, session: "Session", initial: Dict):
        super().__init__(initial)
        self._session = session

    def __setitem__(self, skill_id, state):
        log_deprecation("Session.utterance_states is a legacy view of the "
                        "canonical OVOS-CONVERSE-1 response_mode field and will "
                        "be removed; use response_mode directly",
                        _NEXT_MAJOR_VERSION)
        state_value = getattr(state, "value", state)
        if state_value == UtteranceState.RESPONSE.value:
            self._session.enable_response_mode(skill_id)
        else:
            self._session.disable_response_mode(skill_id)
        # rebuild from the canonical store so the view stays consistent with the
        # single-holder invariant rather than accumulating stale keys. Use the
        # plain-dict ops (super()) here so we don't re-clear response_mode, and
        # project response_mode directly rather than re-reading the deprecated
        # utterance_states property, which would emit a second warning.
        super().clear()
        mode = self._session.response_mode
        if mode and mode.get("skill_id"):
            super().update({mode["skill_id"]: UtteranceState.RESPONSE.value})

    def __delitem__(self, skill_id):
        log_deprecation("Session.utterance_states is a legacy view of the "
                        "canonical OVOS-CONVERSE-1 response_mode field and will "
                        "be removed; use response_mode directly",
                        _NEXT_MAJOR_VERSION)
        self._session.disable_response_mode(skill_id)
        if skill_id in self:
            super().__delitem__(skill_id)

    def pop(self, skill_id, *args):
        log_deprecation("Session.utterance_states is a legacy view of the "
                        "canonical OVOS-CONVERSE-1 response_mode field and will "
                        "be removed; use response_mode directly",
                        _NEXT_MAJOR_VERSION)
        self._session.disable_response_mode(skill_id)
        return super().pop(skill_id, *args)

    def update(self, *args, **kwargs):
        for skill_id, state in dict(*args, **kwargs).items():
            self[skill_id] = state

    def clear(self):
        log_deprecation("Session.utterance_states is a legacy view of the "
                        "canonical OVOS-CONVERSE-1 response_mode field and will "
                        "be removed; use response_mode directly",
                        _NEXT_MAJOR_VERSION)
        self._session.clear_response_mode()
        super().clear()


class IntentContextManagerFrame:
    def __init__(self, entities: List[dict] = None, metadata: Dict = None):
        """One frame of conversation: its entities and the metadata that describes them."""
        self.entities = entities or []
        self.metadata = metadata or {}

    def serialize(self) -> dict:
        return {"entities": self.entities,
                "metadata": self.metadata}

    @staticmethod
    def deserialize(data: Dict):
        return IntentContextManagerFrame(**data)

    def metadata_matches(self, query: Dict = None) -> bool:
        """True when ``query`` is not empty and each of its items is in the metadata."""
        query = query or {}
        result = len(query.keys()) > 0
        for key in query.keys():
            result = result and query[key] == self.metadata.get(key)

        return result

    def merge_context(self, tag: Dict, metadata: Dict):
        """Append the entity ``tag`` and add the metadata keys the frame does not have."""
        self.entities.append(tag)
        for k, v in metadata.items():
            if k not in self.metadata:
                self.metadata[k] = v


class IntentContextManager:
    """
    Context Manager

    Use to track context throughout the course of a conversational session.
    How to manage a session's lifecycle is not captured here.
    """

    def __init__(self, timeout: int = None,
                 frame_stack: List[Tuple[IntentContextManagerFrame,
                 float]] = None,
                 greedy: bool = None, keywords: List[str] = None,
                 max_frames: int = None):

        config = Configuration().get('context', {})
        if timeout is None:
            timeout = config.get('timeout', 2) * 60  # minutes to seconds
        if greedy is None:
            greedy = config.get('greedy', False)
        if keywords is None:
            keywords = config.get('keywords', [])
        if max_frames is None:
            max_frames = config.get('max_frames', 3)

        self.frame_stack = frame_stack or []
        self.timeout = timeout
        self.context_keywords = keywords
        self.context_max_frames = max_frames
        self.context_greedy = greedy

    def serialize(self) -> dict:
        return {"timeout": self.timeout,
                "frame_stack": [(s.serialize(), t) for (s, t)
                                in self.frame_stack]}

    @staticmethod
    def deserialize(data: Dict):
        timeout = data.get("timeout", 2 * 60)
        framestack = [(IntentContextManagerFrame.deserialize(f), t)
                      for (f, t) in data.get("frame_stack", [])]
        return IntentContextManager(timeout, framestack)

    def update_context(self, entities: Dict):
        """Inject each entity, or only the configured keywords when not greedy.

        An entity is ``{'data': [(value, entity_type)], 'key': value,
        'confidence': float}``.
        """
        for context_entity in entities:
            if self.context_greedy:
                self.inject_context(context_entity)
            elif context_entity['data'][0][1] in self.context_keywords:
                self.inject_context(context_entity)

    def clear_context(self):
        """Remove all contexts."""
        self.frame_stack = []

    def remove_context(self, context_id: str):
        """Remove the entities of the context named ``context_id``.

        A frame that has no entity left is dropped.
        """
        frame_stack = []
        for frame, timestamp in self.frame_stack:
            kept = [e for e in frame.entities
                    if self._context_name(e) != context_id]
            if len(kept) == len(frame.entities):
                frame_stack.append((frame, timestamp))
            elif kept:
                frame.entities = kept
                frame_stack.append((frame, timestamp))
        self.frame_stack = frame_stack

    @staticmethod
    def _context_name(entity: Dict) -> Optional[str]:
        """The context name of an entity: ``data`` is ``[(word, name)]`` or the name."""
        data = entity.get('data')
        if isinstance(data, str):
            return data
        if isinstance(data, (list, tuple)) and data \
                and isinstance(data[0], (list, tuple)) and len(data[0]) >= 2:
            return data[0][1]
        return None

    def inject_context(self, entity: Dict, metadata: Dict = None):
        """Add ``entity`` to the top frame when its metadata matches, else to a new top frame."""
        metadata = metadata or {}
        try:
            if self.frame_stack:
                top_frame = self.frame_stack[0]
            else:
                top_frame = None
            if top_frame and top_frame[0].metadata_matches(metadata):
                top_frame[0].merge_context(entity, metadata)
            else:
                frame = IntentContextManagerFrame(entities=[entity],
                                                  metadata=metadata.copy())
                self.frame_stack.insert(0, (frame, time.time()))
        except (IndexError, KeyError):
            pass

    @staticmethod
    def _strip_result(context_features: Iterable):
        """Keep only the latest instance of each keyword."""
        stripped = []
        processed = []
        for feature in context_features:
            keyword = feature['data'][0][1]
            if keyword not in processed:
                stripped.append(feature)
                processed.append(keyword)
        return stripped

    def get_context(self, max_frames: int = None,
                    missing_entities: List[str] = None):
        """Return the entities of the newest ``max_frames`` live frames.

        Confidence decays with frame depth. With ``missing_entities`` (tag
        names), only those entities are returned.
        """
        missing_entities = missing_entities or []

        relevant_frames = [frame[0] for frame in self.frame_stack if
                           time.time() - frame[1] < self.timeout]
        if not max_frames or max_frames > len(relevant_frames):
            max_frames = len(relevant_frames)

        missing_entities = list(missing_entities)
        context = []
        last = ''
        depth = 0
        entity = {}
        for i in range(max_frames):
            frame_entities = [entity.copy() for entity in
                              relevant_frames[i].entities]
            for entity in frame_entities:
                entity['confidence'] = entity.get('confidence', 1.0) \
                                       / (2.0 + depth)
            context += frame_entities

            # Update depth
            if entity['origin'] != last or entity['origin'] == '':
                depth += 1
            last = entity['origin']

        result = []
        if missing_entities:
            for entity in context:
                if entity.get('data') in missing_entities:
                    result.append(entity)
                    # one entity of each kind, unless missing_entities
                    # names the kind more than once
                    missing_entities.remove(entity.get('data'))
        else:
            result = context

        return self._strip_result(result)


class _IntentContextView(IntentContextManager):
    """Adapt-facing frame-stack VIEW projected over ``session.intent_context``.

    The adapt engine uses the legacy ``IntentContextManager`` API. The store
    is the flat OVOS-CONTEXT-1 ``session.intent_context`` map (``key ->
    {value, expires_at, turns_remaining}``). This view keeps the adapt API and
    holds no state: every read projects from ``intent_context`` and every
    write folds back into it.

    Projection mapping (adapt entity <-> CONTEXT-1 entry):

    - a context entity's ``data[0]`` is ``(value, entity_type)``. The
      ``entity_type`` is the adapt spelling of a CONTEXT-1 key, NOT the key:
      it resolves to the stored entry that carries that spelling, and falls
      back to itself when no entry does;
    - a CONTEXT-1 entry projects back to the entity ``{"key": value, "data":
      [(value, adapt_spelling(key))], "confidence": .., "origin": key}``, where
      the adapt spelling of a private ``<skill_id>:<name>`` is the munged
      ``alphanumeric_skill_id + name`` the skill registered its keyword under;
    - decay is carried as ``expires_at = now + timeout`` on write; a dead entry
      (``expires_at`` in the past) is not projected into the frame stack and a
      ``value: null`` flag entry has no taggable surface form so it is omitted
      from the stack (it still gates directly via ``intent_context``, §6).

    Frame timestamps are reconstructed from ``expires_at`` so the inherited
    ``get_context`` timeout filter (``now - ts < timeout``) reproduces the
    canonical liveness test.
    """

    def __init__(self, session: "Session", timeout: int = None,
                 greedy: bool = None, keywords: List[str] = None,
                 max_frames: int = None):
        # No super().__init__: the parent stores a ``frame_stack`` list, and
        # here the stack is a derived property with no backing storage.
        config = Configuration().get('context', {})
        self._session = session
        self.timeout = (config.get('timeout', 2) * 60) if timeout is None else timeout
        self.context_greedy = config.get('greedy', False) if greedy is None else greedy
        self.context_keywords = config.get('keywords', []) if keywords is None else keywords
        self.context_max_frames = config.get('max_frames', 3) if max_frames is None else max_frames

    # --- entity <-> CONTEXT-1 entry mapping ------------------------------
    def _canonical_key(self, entity_type: str) -> Optional[str]:
        """Find the live CONTEXT-1 key an adapt ``entity_type`` stands for.

        An ``entity_type`` is matched first against the adapt spelling of
        every private key in the store, then as itself (a bare key, §2).
        The private match is a heuristic: OVOS-CONTEXT-1 §3 says nothing
        about this reverse, lossy lookup. Returns ``None`` when no stored
        entry carries that spelling.

        Two owner ids that munge to the same alnum form (``tea.skill`` and
        ``tea_skill``) can hold private entries with the same spelling. No
        private match is returned then, so a write meant for one owner
        never changes the entry of the other.
        """
        ctx = self._session.intent_context or {}
        now = time.time()
        matches = [key for key in ctx
                   if ":" in key and _adapt_entity_type(key) == entity_type
                   and self._is_live_entry(ctx[key], now)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            owners = sorted(key.split(":", 1)[0] for key in matches)
            LOG.warning("Private context keys from owners %s collide under "
                        "adapt's alnum munging for entity_type %r; refusing "
                        "to pick a winner, neither owner's entry will be "
                        "read or overwritten by this lookup",
                        owners, entity_type)
        if entity_type in ctx and self._is_live_entry(ctx[entity_type], now):
            return entity_type
        return None

    @staticmethod
    def _is_live_entry(entry: Any, now: float) -> bool:
        """False for a §5.3 tombstone (``value: null``) and for an entry
        whose ``expires_at`` has passed."""
        if not isinstance(entry, dict) or entry.get("value") is None:
            return False
        exp = entry.get("expires_at")
        return exp is None or exp > now

    def _entity_to_entry(self, entity: Dict) \
            -> Tuple[Optional[str], Optional[Dict]]:
        """Map an adapt context entity to a ``(key, CONTEXT-1 entry)`` pair.

        An ``entity_type`` is the adapt spelling of a key, not the key: it
        resolves to the stored entry that carries that spelling, and falls
        back to itself when no entry does.
        """
        data = entity.get('data')
        value = key = None
        if isinstance(data, (list, tuple)) and data \
                and isinstance(data[0], (list, tuple)) and len(data[0]) >= 2:
            value, key = data[0][0], data[0][1]
        elif isinstance(data, str):
            key, value = data, entity.get('key')
        if not key:
            return None, None
        # An entity this view projected carries the canonical key in
        # ``origin``, so a stack read back and written again round-trips to
        # the entry it came from rather than to its adapt spelling.
        origin = entity.get('origin')
        if isinstance(origin, str) and ":" in origin:
            key = origin
        elif ":" not in key:
            key = self._canonical_key(key) or key
        entry: Dict[str, Any] = {"value": value}
        if self.timeout and self.timeout > 0:
            entry["expires_at"] = time.time() + self.timeout
        return key, entry

    @staticmethod
    def _entry_to_entity(key: str, entry: Dict,
                         confidence: float = 1.0) -> Dict:
        """Project a CONTEXT-1 entry back to an adapt context entity.

        The ``entity_type`` the adapt engine reads is the munged spelling the
        skill registered its keyword under, recomputed from the private key
        (see :func:`_adapt_entity_type`). ``origin`` keeps the canonical
        CONTEXT-1 key, so a write back through this view reaches the entry
        the projection came from.
        """
        value = entry.get("value")
        return {"key": value,
                "data": [(value, _adapt_entity_type(key))],
                "confidence": confidence,
                "origin": key}

    def _write(self, payload: Dict[str, Any]):
        """Fold ``payload`` into ``intent_context``, in place.

        A ``None`` payload value is stored as a §5.3 tombstone, not popped.
        """
        with _CONTEXT_LOCK:
            if self._session.intent_context is None:
                self._session.intent_context = {}
            self._session.intent_context.update(payload)
        self._session.touch()

    # --- derived frame stack (read path for the inherited get_context) ---
    @property
    def frame_stack(self) -> List[Tuple[IntentContextManagerFrame, float]]:
        """Project the live, taggable ``intent_context`` entries to a stack.

        Newest-expiring entry first, so the inherited depth-based confidence
        decay in ``get_context`` weights the freshest context highest.
        """
        now = time.time()
        rows = []
        entries = self._session.intent_context or {}
        # A writer that predates OVOS-CONTEXT-1 stores the munged spelling as
        # a bare key BESIDE the private entry the same turn writes. Both
        # project to the one spelling the skill registered, so the bare
        # duplicate is dropped. A bare key with a *different* value is a
        # shared entry of its own (§3), and both frames are kept.
        private_values = {}
        for key, entry in entries.items():
            if ":" in key and self._is_live_entry(entry, now):
                private_values[_adapt_entity_type(key)] = entry.get("value")
        for key, entry in entries.items():
            if not self._is_live_entry(entry, now):
                continue
            if (":" not in key and key in private_values
                    and private_values[key] == entry.get("value")):
                continue
            value = entry.get("value")
            # Only a non-null STRING value is a taggable surface form
            # (OVOS-CONTEXT-1 §7 context-supplied capture). Non-string
            # presence markers some engines use gate directly via
            # ``intent_context`` (§6) and have no place in the tagging stack.
            if not isinstance(value, str):
                continue
            exp = entry.get("expires_at")
            timestamp = (exp - self.timeout) if exp is not None else now
            frame = IntentContextManagerFrame(
                entities=[self._entry_to_entity(key, entry)])
            rows.append((frame, timestamp, exp if exp is not None else float("inf")))
        rows.sort(key=lambda r: r[2], reverse=True)
        return [(frame, ts) for frame, ts, _ in rows]

    @frame_stack.setter
    def frame_stack(self, value):
        """Replace the legacy frame stack.

        Legacy callers prune the stack by assigning a filtered list, so each
        key in the current stack that the new stack does not have is
        tombstoned (§5.3). Entries the stack cannot represent (null flags,
        non-string values) are not changed.
        """
        payload = self._frames_to_entries(value)
        now = time.time()
        ctx = self._session.intent_context or {}
        for frame, _ts in self.frame_stack:
            origin = frame.entities[0]["origin"]
            payload.setdefault(origin, None)
            # the bare twin that frame_stack hides behind this private origin
            # is tombstoned too, or it reappears once the private entry is gone
            bare = _adapt_entity_type(origin)
            if ":" in origin and bare in ctx \
                    and self._is_live_entry(ctx[bare], now) \
                    and ctx[bare].get("value") == ctx[origin].get("value"):
                payload.setdefault(bare, None)
        self._write(payload)

    def _frames_to_entries(self, frames) -> Dict[str, Any]:
        """Project a legacy ``[(frame, ts), ...]`` stack to CONTEXT-1 entries.

        ``expires_at`` is the frame's own ``ts + timeout``, the legacy
        liveness rule. A frame that is already stale under that rule is
        skipped.
        """
        payload: Dict[str, Any] = {}
        now = time.time()
        for frame, ts in (frames or []):
            for entity in getattr(frame, "entities", []):
                key, entry = self._entity_to_entry(entity)
                if not key:
                    continue
                if self.timeout and self.timeout > 0:
                    expires_at = (ts if ts is not None else now) + self.timeout
                    if expires_at <= now:
                        continue  # dead under legacy semantics — stays dead
                    entry["expires_at"] = expires_at
                payload[key] = entry
        return payload

    # --- write path overrides -------------------------------------------
    def inject_context(self, entity: Dict, metadata: Dict = None):
        """Fold an adapt entity into ``intent_context``.

        An entity this view projected carries the canonical key in ``origin``,
        so a write back lands on the entry it came from.

        An ``entity_type`` that no stored entry carries mints a bare key,
        which OVOS-CONTEXT-1 §3 reads as a SHARED entry. A peer that predates
        the private-key read side can tag from that spelling only.
        """
        key, entry = self._entity_to_entry(entity)
        if not key:
            return
        payload = {key: entry}
        payload.update(self._expired_twin_tombstone(key, entry))
        self._write(payload)

    def _expired_twin_tombstone(self, key: str,
                                entry: Dict) -> Dict[str, None]:
        """``{bare: None}`` when a bare twin this view published is about to go
        stale, else ``{}``.

        A writer that predates OVOS-CONTEXT-1 stores the munged spelling as a
        bare key beside the private entry the same turn writes, and
        :meth:`frame_stack` hides the duplicate. When this view writes a new
        value to the private entry, the twin becomes a second, stale answer
        for the same spelling.

        OVOS-CONTEXT-1 §5 permits a component to delete a shared entry it did
        not set only as part of its user-visible purpose. The twin must
        therefore be this view's own prior output: it is live, its value
        equals the private entry's, and its spelling is the adapt projection
        of the private key. The test runs **before** the write, because the
        write destroys the value equality.

        These conditions are a proxy: §2 records no owner for a bare key. A
        shared entry of another component that has the same value is retired
        too (decision ``context1-twin-tombstone-backcompat``).
        """
        if ":" not in key:
            return {}
        bare = _adapt_entity_type(key)
        if bare == key:
            return {}
        ctx = self._session.intent_context or {}
        current = ctx.get(key)
        twin = ctx.get(bare)
        if not isinstance(current, dict) or twin is None:
            # no private entry to shadow, so no twin of ours to retire
            return {}
        now = time.time()
        if not self._is_live_entry(twin, now) \
                or not self._is_live_entry(current, now) \
                or twin.get("value") != current.get("value"):
            return {}
        if entry.get("value") == current.get("value"):
            # The write changes no value, so the twin stays an exact
            # duplicate and §5 gives no permission to delete it. set_context
            # re-sets the same value on every re-entry, and the twin is the
            # only spelling a pre-CONTEXT-1 peer can read.
            return {}
        return {bare: None}

    def remove_context(self, context_id: str):
        # a tombstone (null entry, §5.3) rather than a pop, so the removal
        # propagates when this session is serialized into a sync payload; a
        # missing key is a silent no-op, matching the canonical remover.
        # ``context_id`` is an adapt spelling, so it resolves through the same
        # projection the read side uses.
        key = self._canonical_key(context_id)
        if key is not None:
            payload = {key: None}
            # a bare entry with the same adapt spelling and value is hidden
            # behind the private entry (frame_stack's dedup above); leaving
            # it live means it reappears once the private entry is gone
            ctx = self._session.intent_context or {}
            if key != context_id and context_id in ctx \
                    and self._is_live_entry(ctx[context_id], time.time()) \
                    and ctx[context_id].get("value") == ctx[key].get("value"):
                payload[context_id] = None
            self._write(payload)

    def clear_context(self):
        # every entry becomes a tombstone, in place: the map keeps its object
        # identity, stays a dict (never ``None``), and the clear propagates as
        # §5.3 null-deletes when the session is serialized into a sync payload.
        with _CONTEXT_LOCK:
            ctx = self._session.intent_context
            if ctx:
                for key in ctx:
                    ctx[key] = None
        self._session.touch()



def _require_fold_number(value, what: str) -> None:
    """Reject a number the fold cannot do float arithmetic with.

    ``None`` is accepted: the fold uses the current time for it. ``what`` is
    the field name in the error message.

    Raises:
        TypeError: ``value`` is neither ``None`` nor an int/float.
        ValueError: ``value`` is an int too large for a float (``10**400``).
    """
    if value is None:
        return
    if not isinstance(value, (int, float)):
        raise TypeError(f"{what} must be a number or null, got {type(value).__name__}")
    try:
        float(value)
    except OverflowError as error:
        raise ValueError(f"{what} is too large") from error


def _validate_legacy_context_shape(raw) -> None:
    """Reject a legacy ``context`` the session fold cannot consume.

    ``IntentContextManager.deserialize`` accepts shapes that later raise in
    the ``Session.__init__`` fold, outside the handlers written for
    ``deserialize``. This returns normally only when neither can raise for
    shape reasons.

    The accepted shape is what ``IntentContextManager.serialize`` emits:
    ``frame_stack`` a list of ``(frame, timestamp)`` pairs, each frame a
    mapping, its ``entities`` a list of mappings, each timestamp a number or
    null. Tuples are accepted alongside lists.

    Raises:
        TypeError: a container or scalar has the wrong type.
        ValueError: a ``frame_stack`` item is not a pair, or a number
            overflows a float.
    """
    if not isinstance(raw, dict):
        raise TypeError(f"context must be a mapping, got {type(raw).__name__}")
    _require_fold_number(raw.get("timeout"), "context timeout")
    frames = raw.get("frame_stack", [])
    if not isinstance(frames, (list, tuple)):
        raise TypeError(
            f"frame_stack must be a list, got {type(frames).__name__}")
    for frame in frames:
        if not (isinstance(frame, (list, tuple)) and len(frame) == 2):
            raise ValueError(
                "each frame_stack item must be a (frame, timestamp) pair")
        payload, timestamp = frame
        _require_fold_number(timestamp, "frame timestamp")
        if not isinstance(payload, dict):
            raise TypeError(
                f"frame must be a mapping, got {type(payload).__name__}")
        entities = payload.get("entities", [])
        if not isinstance(entities, (list, tuple)):
            raise TypeError(
                f"frame entities must be a list, got {type(entities).__name__}")
        for entity in entities:
            if not isinstance(entity, dict):
                raise TypeError(
                    f"each entity must be a mapping, got {type(entity).__name__}")
            # The key is derived as _entity_to_entry does, and the fold uses
            # it as a dict key. The fold skips an entity with a falsy key.
            data = entity.get("data")
            key = None
            if isinstance(data, (list, tuple)) and data \
                    and isinstance(data[0], (list, tuple)) and len(data[0]) >= 2:
                key = data[0][1]
            elif isinstance(data, str):
                key = data
            if key and not isinstance(key, str):
                raise TypeError(
                    f"context entity key must be a string, got "
                    f"{type(key).__name__}")


class Session(_SpecSession):
    """OVOS-SESSION-1 carrier with the bus-client lifecycle layered on top.

    The wire shape and the handler helpers come unchanged from
    :class:`ovos_spec_tools.session.Session`. This subclass adds:

    - **deployment defaults**: a uuid4 ``session_id`` when none is given, and
      the configured ``lang`` / blacklists / ``pipeline``;
    - **lifecycle bookkeeping**: ``touch()`` / ``touch_time`` /
      ``expiration_seconds`` / ``expired()``, and ``SessionManager``
      registration on every mutation;
    - **bus-client-only state**: unit / format preferences, the speaking /
      recording flags;
    - **back-compat projections**: the legacy ``active_skills`` /
      ``utterance_states`` / ``context`` views. Each is a DERIVED view over
      ``active_handlers`` / ``response_mode`` / ``intent_context``, never a
      parallel store. Access warns. ``serialize`` emits the legacy keys as
      derived duplicates and ``deserialize`` folds them back.
    """

    def __init__(self, session_id: str = None,
                 expiration_seconds: int = None,
                 active_skills: List[List[Union[str, float]]] = None,
                 utterance_states: Dict = None,
                 active_handlers: Optional[List[Dict]] = None,
                 converse_handlers: Optional[List[Dict]] = None,
                 response_mode: Optional[Dict] = None,
                 lang: str = None,
                 context: IntentContextManager = None,
                 site_id: Optional[str] = None,
                 pipeline: List[str] = None,
                 stt_prefs: Dict = None,
                 tts_prefs: Dict = None,
                 location_prefs: Dict = None,
                 system_unit: str = None,
                 time_format: str = None,
                 date_format: str = None,
                 is_speaking: bool = False,
                 is_recording: bool = False,
                 blacklisted_intents: Optional[List[str]] = None,
                 blacklisted_skills: Optional[List[str]] = None,
                 blacklisted_pipelines: Optional[List[str]] = None,
                 persona_id: Optional[str] = None,
                 fallback_handlers: Optional[List[str]] = None,
                 **canonical_kwargs):
        """
        A value that is not given comes from the configuration.

        Parameters:
            session_id (str): a new UUID when not given.
            expiration_seconds (int): -1 for no expiration.
            active_skills: DEPRECATED `[skill_id, activated_at]` pairs. Seeds
                `active_handlers` when that is not given.
            utterance_states (Dict): DEPRECATED `{skill_id: UtteranceState}`.
                Seeds `response_mode` when that is not given.
            context (IntentContextManager): DEPRECATED frame stack. Its entities
                fold into `intent_context` when that is empty.
            stt_prefs (Dict): Deprecated; provided value will be ignored.
            tts_prefs (Dict): Deprecated; provided value will be ignored.
            location_prefs (Dict): OVOS-SESSION-1 §3.5 `location`, as `{lat, lon, tz}`
                or the legacy nested mycroft.conf shape. `None` means this process
                ORIGINATES the session, and the configured location is stamped. An
                explicit value, `{}` included, is stored as given: a session rebuilt
                from a received carrier never receives a stamp.
            **canonical_kwargs: every other ``ovos_spec_tools.Session`` field,
                forwarded to the parent. An unknown key raises there.
        """
        if tts_prefs:
            log_deprecation("'tts_prefs' kwarg has been deprecated! value will be ignored", "0.1.0")
        if stt_prefs:
            log_deprecation("'stt_prefs' kwarg has been deprecated! value will be ignored", "0.1.0")

        config = Configuration()
        session_id = session_id or str(uuid4())
        blacklisted_skills = (blacklisted_skills or
                              config.get("skills", {}).get("blacklisted_skills", []))
        blacklisted_intents = (blacklisted_intents or
                               config.get("intents", {}).get("blacklisted_intents", []))
        blacklisted_pipelines = (blacklisted_pipelines or
                                 config.get("intents", {}).get("blacklisted_pipelines", []))
        lang = standardize_lang(lang or config.get("lang", "en-us"))
        # OVOS-BRIDGE-1 §3.3: an unset site_id MUST stay absent, with no
        # sentinel such as "unknown".
        site_id = site_id or config.get("site_id") or None
        pipeline = pipeline or config.get('intents', {}).get("pipeline") or [
            "stop_high",
            "converse",
            "padatious_high",
            "adapt_high",
            "fallback_high",
            "stop_medium",
            "padatious_medium",
            "adapt_medium",
            "adapt_low",
            "common_qa",
            "fallback_medium",
            "fallback_low"
        ]

        if not active_handlers and active_skills:
            active_handlers = self._pairs_to_handler_objects(active_skills)
        # a legacy {skill_id: "response"} entry becomes the holder
        if response_mode is None and utterance_states:
            ttl = config.get("skills", {}).get("converse", {}).get("response_timeout", 300)
            for skill_id, state in utterance_states.items():
                if state == UtteranceState.RESPONSE.value:
                    response_mode = {"skill_id": skill_id,
                                     "expires_at": time.time() + ttl}

        # ``location_prefs`` is the alias of the canonical ``location`` field,
        # and wins when both are given.
        location = (location_prefs if location_prefs is not None
                   else canonical_kwargs.pop("location", None))
        canonical_kwargs.pop("location", None)
        # OVOS-SESSION-1 §3.5: the origin of a session declares its configured
        # location. An explicit value, ``{}`` included, is never replaced.
        if location is None:
            location = _configured_location() or None

        super().__init__(session_id=session_id,
                         lang=lang,
                         site_id=site_id,
                         pipeline=pipeline,
                         blacklisted_skills=blacklisted_skills,
                         blacklisted_intents=blacklisted_intents,
                         blacklisted_pipelines=blacklisted_pipelines,
                         active_handlers=active_handlers,
                         converse_handlers=converse_handlers,
                         response_mode=response_mode,
                         persona_id=persona_id,
                         fallback_handlers=fallback_handlers,
                         location=_normalize_location_input(location or {}),
                         **canonical_kwargs)

        self.system_unit = system_unit or config.get("system_unit", "metric")
        self.date_format = date_format or config.get("date_format", "DMY")
        self.time_format = time_format or config.get("time_format", "full")
        self.is_recording = is_recording
        self.is_speaking = is_speaking
        # unknown top-level carrier keys, propagated as they came (§2.4)
        self._carrier_extras: Dict[str, Any] = {}
        self.touch_time = int(time.time())
        self.expiration_seconds = expiration_seconds or \
                                  config.get('session', {}).get("ttl", -1)
        # A legacy frame stack folds into ``intent_context`` only when that is
        # empty. The map is written directly: touch() here would recurse
        # under the registry lock, because the SessionManager fold re-enters
        # construction via deserialize().
        if context is not None and not self.intent_context:
            entries = _IntentContextView(
                self, timeout=getattr(context, "timeout", None)
            )._frames_to_entries(getattr(context, "frame_stack", []))
            if entries:
                self.intent_context = entries

        self._normalize_empty_containers()

    def _normalize_empty_containers(self):
        """Fold ``None`` canonical collection fields back to ``[]`` / ``{}``."""
        for name in _CANONICAL_LIST_FIELDS:
            if getattr(self, name) is None:
                setattr(self, name, [])
        for name in _CANONICAL_DICT_FIELDS:
            if getattr(self, name) is None:
                setattr(self, name, {})

    def _context_view(self) -> "_IntentContextView":
        """Return the cached adapt-style view over ``intent_context``.

        ``update_from`` swaps ``__dict__``, which carries the cache to another
        session object, so the view is rebuilt when it is bound to another one.
        """
        view = self.__dict__.get("_ctx_view")
        if view is None or view._session is not self:
            view = _IntentContextView(self)
            self.__dict__["_ctx_view"] = view
        return view

    @property
    def context(self) -> "_IntentContextView":
        """DEPRECATED adapt-style frame-stack view of ``intent_context``."""
        log_deprecation("Session.context (the IntentContextManager frame stack) "
                        "is a legacy view of the canonical "
                        "OVOS-CONTEXT-1 session.intent_context map and will be "
                        "removed; use intent_context directly",
                        _NEXT_MAJOR_VERSION)
        return self._context_view()

    @property
    def timezone(self) -> Optional[str]:
        """
        The IANA timezone code of the session: ``location.tz`` (OVOS-SESSION-1
        §3.5), else the configured timezone, else `None`.
        """
        return self.location.get('tz') or \
            Configuration().get("location", {}).get("timezone", {}).get("code")

    @property
    def location_preferences(self) -> Dict[str, Any]:
        """DEPRECATED legacy nested view of ``location``.

        Reconstructs the pre-spec mycroft.conf shape (``city``/
        ``coordinate``/``timezone``) for callers written before
        OVOS-SESSION-1 §3.5 adopted the flat ``{lat, lon, tz}`` wire shape.
        ``city``/``state``/``country`` have no slot in the three-key field --
        they are read from deployment configuration, not from session state.
        """
        log_deprecation("Session.location_preferences is a legacy nested "
                        "view of the canonical OVOS-SESSION-1 §3.5 "
                        "'location' field ({lat, lon, tz}); use "
                        "session.location directly",
                        _NEXT_MAJOR_VERSION)
        cfg = Configuration().get("location", {}) or {}
        tz_code = self.location.get("tz")
        if not tz_code:
            timezone = dict(cfg.get("timezone", {}) or {})
        else:
            # an unknown zone gives the code alone, never the offsets of
            # another zone
            timezone = _timezone_block(tz_code) or {"code": tz_code}
        return {
            "city": cfg.get("city", {}),
            "coordinate": {
                "latitude": self.location.get(
                    "lat", cfg.get("coordinate", {}).get("latitude")),
                "longitude": self.location.get(
                    "lon", cfg.get("coordinate", {}).get("longitude")),
            },
            "timezone": timezone,
        }

    @location_preferences.setter
    def location_preferences(self, value: Optional[Dict[str, Any]]):
        log_deprecation("Session.location_preferences is a legacy nested "
                        "view of the canonical OVOS-SESSION-1 §3.5 "
                        "'location' field ({lat, lon, tz}); use "
                        "session.location directly",
                        _NEXT_MAJOR_VERSION)
        self.location = _normalize_location_input(value or {}) or {}

    # Overrides that touch() after the mutation, to register the change.
    def add_active_handler(self, skill_id: str,
                           activated_at: Optional[float] = None):
        super().add_active_handler(skill_id, activated_at)
        self.touch()

    def remove_active_handler(self, skill_id: str):
        super().remove_active_handler(skill_id)
        self.touch()

    def add_converse_handler(self, skill_id: str,
                             activated_at: Optional[float] = None,
                             cap: Optional[int] = DEFAULT_CONVERSE_HANDLERS_CAP):
        # `cap` is the OVOS-CONVERSE-1 §2.1 per-insertion limit, passed by
        # the orchestrator. It is not session state.
        super().add_converse_handler(skill_id, activated_at, cap=cap)
        self.touch()

    def remove_converse_handler(self, skill_id: str):
        super().remove_converse_handler(skill_id)
        self.touch()

    def prune_converse_handlers(self, ttl: float, now: Optional[float] = None):
        super().prune_converse_handlers(ttl, now)
        self.touch()

    def set_response_mode(self, skill_id: str, expires_at: float):
        super().set_response_mode(skill_id, expires_at)
        self.touch()

    def clear_response_mode(self, skill_id: Optional[str] = None):
        super().clear_response_mode(skill_id)
        self.touch()

    # OVOS-CONTEXT-1 §2/§3.1 intent-context mutators. They mutate the map in
    # place, so the map object that other views hold keeps its identity.
    def set_intent_context(self, key: str, value: Any = None, *,
                           scope: str = "private",
                           owner_id: Optional[str] = None,
                           expires_at: Optional[float] = None,
                           turns_remaining: Optional[int] = None):
        """Write/replace one OVOS-CONTEXT-1 §2 intent-context entry.

        ``key`` is resolved to its stored form per §3.1 (``private`` ->
        ``<owner_id>:<key>``, ``shared`` -> the bare ``<key>``) and mapped to
        the §2 entry ``{value, expires_at?, turns_remaining?}``, decay fields
        omitted when unset. A private write without an ``owner_id`` raises
        ``ValueError`` — a silently dropped context write is a debugging trap.
        """
        stored = resolve_key(key, scope, owner_id)
        if stored is None:
            raise ValueError(f"cannot set private intent_context '{key}' "
                             f"without an owner_id; pass owner_id=<skill_id> "
                             f"or scope='shared'")
        entry: Dict[str, Any] = {"value": value}
        if expires_at is not None:
            entry["expires_at"] = expires_at
        if turns_remaining is not None:
            entry["turns_remaining"] = turns_remaining
        with _CONTEXT_LOCK:
            if self.intent_context is None:
                self.intent_context = {}
            self.intent_context[stored] = entry
        self.touch()

    def remove_intent_context(self, key: str, *,
                              scope: str = "private",
                              owner_id: Optional[str] = None):
        """Remove one OVOS-CONTEXT-1 intent-context entry by its declaration.

        The ``key`` is resolved per §3.1 and **tombstoned**: replaced in
        place by a ``null`` entry, which travels in the sync payload as a
        §5.3 null-delete. A popped key would read as "unchanged". A missing
        key is a silent no-op.
        """
        stored = resolve_key(key, scope, owner_id)
        with _CONTEXT_LOCK:
            ctx = self.intent_context
            if stored is None or not ctx or ctx.get(stored) is None:
                return
            ctx[stored] = None
        self.touch()

    def clear_intent_context(self):
        """Remove every OVOS-CONTEXT-1 intent-context entry.

        Each entry becomes a §5.3 tombstone (see
        :meth:`remove_intent_context`), applied in place so the map keeps its
        object identity and stays a dict, never ``None``.
        """
        with _CONTEXT_LOCK:
            ctx = self.intent_context or {}
            live = [key for key, entry in ctx.items() if entry is not None]
            for key in live:
                ctx[key] = None
        if live:
            self.touch()

    # Back-compat projections over the canonical spec fields.
    @property
    def active_skills(self) -> List[List[Union[str, float]]]:
        """DEPRECATED view of `active_handlers` as `[skill_id, activated_at]` pairs."""
        log_deprecation("Session.active_skills is a legacy view of the "
                        "canonical OVOS-PIPELINE-1 active_handlers field and "
                        "will be removed; use active_handlers directly",
                        _NEXT_MAJOR_VERSION)
        return [[h["skill_id"], h["activated_at"]] for h in self.active_handlers]

    @active_skills.setter
    def active_skills(self, value: Optional[List[List[Union[str, float]]]]):
        """Assigning legacy pairs rewrites the canonical `active_handlers` store."""
        log_deprecation("Session.active_skills is a legacy view of the "
                        "canonical OVOS-PIPELINE-1 active_handlers field and "
                        "will be removed; use active_handlers directly",
                        _NEXT_MAJOR_VERSION)
        self.active_handlers = self._coerce_handlers(
            self._pairs_to_handler_objects(value))

    @staticmethod
    def _pairs_to_handler_objects(value) -> List[Dict[str, Any]]:
        """Translate the legacy active_skills shapes into spec handler objects.

        A `[skill_id, activated_at]` pair becomes a `{skill_id, activated_at}`
        object. A bare `skill_id` string, a `[skill_id]` pair or a
        `[skill_id, None]` pair becomes a `{skill_id}` object with no
        `activated_at`: the parent gives it the current time (CONVERSE-1
        §2.1). Any other entry is passed as it is, for the parent to validate.
        """
        out: List[Dict[str, Any]] = []
        for entry in value or []:
            if isinstance(entry, dict):
                out.append(entry)
            elif isinstance(entry, str):
                out.append({"skill_id": entry})
            elif isinstance(entry, (list, tuple)) and entry:
                handler = {"skill_id": entry[0]}
                if len(entry) > 1 and entry[1] is not None:
                    handler["activated_at"] = entry[1]
                out.append(handler)
            else:
                out.append(entry)
        return out

    @property
    def utterance_states(self) -> Dict:
        """
        DEPRECATED view of `response_mode` as `{skill_id: state}`.

        Only the current holder is in it, as `RESPONSE`. The dict writes
        through: an in-place mutation changes `response_mode`.
        """
        log_deprecation("Session.utterance_states is a legacy view of the "
                        "canonical OVOS-CONVERSE-1 response_mode field and will "
                        "be removed; use response_mode directly",
                        _NEXT_MAJOR_VERSION)
        if self.response_mode and self.response_mode.get("skill_id"):
            projection = {self.response_mode["skill_id"]: UtteranceState.RESPONSE.value}
        else:
            projection = {}
        return _UtteranceStatesView(self, projection)

    @utterance_states.setter
    def utterance_states(self, value: Optional[Dict]):
        """Assigning legacy utterance_states rewrites the structured `response_mode`."""
        log_deprecation("Session.utterance_states is a legacy view of the "
                        "canonical OVOS-CONVERSE-1 response_mode field and will "
                        "be removed; use response_mode directly",
                        _NEXT_MAJOR_VERSION)
        self.response_mode = None
        for skill_id, state in (value or {}).items():
            if state == UtteranceState.RESPONSE.value:
                self.enable_response_mode(skill_id)

    def touch(self):
        """Update touch_time and register the session with the SessionManager."""
        self.touch_time = int(time.time())
        SessionManager.update(self)

    def expired(self) -> bool:
        """
        Return True if the session has expired

        DEPRECATED: session expiry is not part of OVOS-SESSION-1, and the
        registry never expires sessions.
        """
        log_deprecation("Session.expired()/touch_time/expiration_seconds are "
                        "not part of OVOS-SESSION-1 and will be removed",
                        _NEXT_MAJOR_VERSION)
        if self.expiration_seconds < 0:
            return False
        return int(time.time()) - self.touch_time > self.expiration_seconds

    def __str__(self):
        return "{%s,%d}" % (str(self.session_id), self.touch_time)

    def enable_response_mode(self, skill_id: str):
        """Back-compat `set_response_mode` with the configured TTL."""
        ttl = Configuration().get("skills", {}).get("converse", {}).get("response_timeout", 300)
        self.set_response_mode(skill_id, time.time() + ttl)

    def disable_response_mode(self, skill_id: str):
        """Back-compat `clear_response_mode`."""
        self.clear_response_mode(skill_id)

    def activate_skill(self, skill_id: str):
        """Back-compat `add_active_handler`."""
        self.add_active_handler(skill_id)

    def deactivate_skill(self, skill_id: str):
        """Back-compat `remove_active_handler`."""
        self.remove_active_handler(skill_id)

    def is_active(self, skill_id: str) -> bool:
        return any(h.get("skill_id") == skill_id for h in self.active_handlers)

    def clear(self):
        """
        Clear active_handlers
        """
        self.active_handlers = []
        self.touch()

    def serialize(self) -> dict:
        """
        Return the JSON-serializable dict of the session.

        The parent emits the OVOS-SESSION-1 fields, and omits the empty ones
        (§2.1). The legacy `active_skills`, `utterance_states`, `context` and
        nested `location.timezone` keys are added, derived from the canonical
        state, with the bus-client-only preference and flag fields.
        """
        data = super().to_dict()

        # The legacy keys are computed inline, not read from the deprecated
        # properties, so that serialize() logs no deprecation warning.
        mode = self.response_mode or {}
        data.update({
            "active_skills": [[h["skill_id"], h["activated_at"]]
                              for h in self.active_handlers],
            "utterance_states": ({mode["skill_id"]: UtteranceState.RESPONSE.value}
                                 if mode.get("skill_id") else {}),
            "session_id": self.session_id,
            "context": self._context_view().serialize(),
            "system_unit": self.system_unit,
            "time_format": self.time_format,
            "date_format": self.date_format,
            "is_speaking": self.is_speaking,
            "is_recording": self.is_recording,
        })
        # OVOS-SESSION-1 §3.5/§2.1: location is omitted when it is empty
        if self.location:
            location = dict(self.location)
            # ``location.timezone.code`` is the pre-spec key for ``tz``. No
            # deprecation warning: only a READER can act on one.
            if "tz" in location:
                location["timezone"] = {"code": location["tz"]}
            data["location"] = location
        else:
            data.pop("location", None)
        for key, value in self._carrier_extras.items():
            data.setdefault(key, copy.deepcopy(value))
        return data

    def update_history(self, message: Message = None):
        """
        Add a message to history and then prune history
        @param message: Message to append to history
        """
        LOG.warning("update_history has been deprecated, "
                    "session no longer has a message history")

    @classmethod
    def from_dict(cls, payload: Optional[Dict[str, Any]]) -> "Session":
        """Same as `deserialize`, so that the legacy aliases survive."""
        return cls.deserialize(payload)

    @staticmethod
    def deserialize(data: Dict):
        """
        Build a Session from the dict that serialize() gives.

        The canonical parser extracts every OVOS-SESSION-1 field. The
        bus-client-only state and the legacy aliases (``active_skills``,
        ``utterance_states``, ``context``) are read on top of that.

        Raises:
            MalformedSession: the carrier itself is not an object. A malformed
                legacy ``context`` does NOT raise: per §2.5 it is logged and
                treated as omitted.
        """
        data = data or {}
        # from_dict() applies the SESSION-1 §2 parsing rules. The fields are
        # read back as attributes, not from to_dict(), which would also give
        # the bus-client-only keys that from_dict() puts in `extras`. Empty
        # values are dropped: an empty active_handlers must not block the
        # legacy active_skills seeding in __init__.
        _canon = _SpecSession.from_dict(data)
        canonical_kwargs = {name: value
                            for name in SESSION1_REGISTERED_FIELDS
                            if (value := getattr(_canon, name))}
        # these are explicit __init__ params, so they leave the canonical bag
        uid = canonical_kwargs.pop("session_id", None) or DEFAULT_SESSION_ID
        lang = canonical_kwargs.pop("lang", None)
        site_id = canonical_kwargs.pop("site_id", None)
        pipeline = canonical_kwargs.pop("pipeline", [])
        blacklisted_skills = canonical_kwargs.pop("blacklisted_skills", [])
        blacklisted_intents = canonical_kwargs.pop("blacklisted_intents", [])
        # `location` is read from the raw dict below, because the canonical
        # parser drops the legacy nested shape
        canonical_kwargs.pop("location", None)

        # the legacy aliases seed the canonical stores only when the
        # canonical keys are absent
        active = []
        legacy = data.get("active_skills")
        if legacy is not None and "active_handlers" not in canonical_kwargs:
            try:
                if not isinstance(legacy, (list, tuple)):
                    raise MalformedSession(
                        f"expected an array, got {type(legacy).__name__}")
                active = Session._pairs_to_handler_objects(legacy)
                if active:
                    _SpecSession(active_handlers=active)
            except MalformedSession as error:
                LOG.warning(
                    "OVOS-SESSION-1 §2: `active_skills` is malformed (%s); "
                    "treating as omitted", error)
                active = []
        states = {}
        legacy = data.get("utterance_states")
        if legacy is not None and data.get("response_mode") is None:
            try:
                if not isinstance(legacy, dict):
                    raise MalformedSession(
                        f"expected an object, got {type(legacy).__name__}")
                if not all(isinstance(key, str) for key in legacy):
                    raise MalformedSession("skill ids must be strings")
                states = legacy
            except MalformedSession as error:
                LOG.warning(
                    "OVOS-SESSION-1 §2: `utterance_states` is malformed (%s); "
                    "treating as omitted", error)

        # A legacy producer sends a ``context`` frame stack. The constructor
        # folds it into ``intent_context`` when that is absent.
        try:
            raw_context = data.get("context", {})
            if raw_context is None:
                # an explicit null is an ABSENT context (§2.1), not a
                # malformed one
                raw_context = {}
            _validate_legacy_context_shape(raw_context)
            context = IntentContextManager.deserialize(raw_context)
        except (AttributeError, TypeError, ValueError) as error:
            # §2.5 is field-by-field: a malformed field is treated as omitted
            # and the rest of the session is kept.
            LOG.warning(
                "OVOS-SESSION-1 §2: `context` is malformed (%s); "
                "treating as omitted", error)
            context = IntentContextManager()
        location = data.get("location", {})
        system_unit = data.get("system_unit")
        date_format = data.get("date_format")
        time_format = data.get("time_format")
        is_recording = data.get("is_recording", False)
        is_speaking = data.get("is_speaking", False)

        # the keys read above are not unknown to this class; a null is omitted (§2)
        read_here = {"active_skills", "utterance_states", "context",
                     "system_unit", "date_format", "time_format",
                     "is_recording", "is_speaking"}
        sess = Session(uid,
                       active_skills=active,
                       utterance_states=states,
                       lang=lang,
                       context=context,
                       pipeline=pipeline,
                       site_id=site_id,
                       location_prefs=location,
                       system_unit=system_unit,
                       date_format=date_format,
                       time_format=time_format,
                       is_recording=is_recording,
                       is_speaking=is_speaking,
                       blacklisted_intents=blacklisted_intents,
                       blacklisted_skills=blacklisted_skills,
                       **canonical_kwargs)
        sess._carrier_extras = {key: copy.deepcopy(value)
                                for key, value in data.items()
                                if key not in SESSION1_REGISTERED_FIELDS
                                and key not in read_here
                                and value is not None}
        return sess

    @staticmethod
    def from_message(message: Message = None):
        """
        Get a Session for the given message.

        An absent session (no ``session`` key, or an explicit ``null``) gives
        the default session (SESSION-1 §2.1). With no ``message``, the call
        stack is searched for one.

        @raises MalformedSession: the message carries a non-object session
            (SESSION-1 §2.5)
        """
        message = message or dig_for_message()
        session = message.context.get("session") if message else None
        if session is not None:
            lang = message.context.get("lang") or message.data.get("lang")
            # deserialize rejects a non-dict carrier with MalformedSession
            if isinstance(session, dict) and lang and "lang" not in session:
                session["lang"] = lang
            return Session.deserialize(session)
        if message:
            LOG.warning(f"No session context in message:{message.msg_type}")
            LOG.debug(f"Update ovos-bus-client or add `session` to "
                      f"`message.context` where emitted. "
                      f"context={message.context}")
        else:
            LOG.warning(f"No message found, using default session")
        return SessionManager.get_default_session()


class _BusSessionManagerMixin:
    """OVOS bus integration grafted onto the spec-tools SessionManager registry.

    There is **one** ``SessionManager`` class and registry. These methods are
    *copied onto* :class:`ovos_spec_tools.session.SessionManager` at import
    (see the bottom of this module), not held on a subclass. A subclass
    shadows the shared ``sessions`` dict when a caller reassigns
    ``SessionManager.sessions``, and then ``Message.forward`` / ``reply``
    stamp from another registry.

    Adds the default-session broadcast, the recording / speaking state
    handlers and the intent-context sync, and overrides ``get`` / ``update`` /
    ``reset_default_session``.
    """
    bus = None
    #: Pre-spec mirror of ``sessions["default"]``: written, never read here.
    #: Removed in <_NEXT_MAJOR_VERSION>.
    default_session: Optional[Session] = None

    @classmethod
    def get_default_session(cls) -> Session:
        """Return the session of the reserved default id, created on first use."""
        sess = cls.sessions.get(DEFAULT_SESSION_ID)
        if sess is None:
            # CONSTRUCT, do not deserialize: this box originates its default
            # session, and only the constructor stamps the configured
            # location (OVOS-SESSION-1 §3.5).
            sess = cls.session_cls(session_id=DEFAULT_SESSION_ID)
            cls.sessions[DEFAULT_SESSION_ID] = sess
        cls.default_session = sess
        return sess

    @classmethod
    def _broadcast_default_session(cls, message=None):
        """Emit the legacy ``ovos.session.update_default`` default-session echo."""
        if cls.bus:
            message = message or Message(LEGACY_SESSION_SYNC)
            cls.bus.emit(message.reply(LEGACY_SESSION_UPDATE_DEFAULT,
                                       {"session_data": cls.get_default_session().serialize()}))

    @classmethod
    def sync(cls, message=None):
        """DEPRECATED: broadcast the default session on the bus."""
        log_deprecation("SessionManager.sync / the default-session broadcast is "
                        "legacy; the default session propagates by value-passing "
                        "like any other session",
                        _NEXT_MAJOR_VERSION)
        cls._broadcast_default_session(message)

    @classmethod
    def connect_to_bus(cls, bus):
        """Attach the registry to ``bus`` and subscribe its handlers.

        Nothing is announced (OVOS-SESSION-2 §2.7).
        """
        cls.bus = bus
        cls.bus.on("recognizer_loop:record_begin", cls.handle_recording_start)
        cls.bus.on("recognizer_loop:record_end", cls.handle_recording_end)
        cls.bus.on("recognizer_loop:audio_output_start", cls.handle_audio_output_start)
        cls.bus.on("recognizer_loop:audio_output_end", cls.handle_audio_output_end)
        cls.bus.on(LEGACY_SESSION_SYNC, cls.handle_session_sync)

    @classmethod
    def prune_sessions(cls):
        """
        Discard any expired sessions

        DEPRECATED: session expiry is not part of OVOS-SESSION-1.
        """
        log_deprecation("SessionManager.prune_sessions / session expiry are not "
                        "part of OVOS-SESSION-1 and will be removed",
                        _NEXT_MAJOR_VERSION)
        # mutate the shared registry dict in place, do NOT rebind it
        keep = {sid: s for sid, s in cls.sessions.items()
                if not (s.expiration_seconds >= 0
                        and int(time.time()) - s.touch_time > s.expiration_seconds)}
        cls.sessions.clear()
        cls.sessions.update(keep)

    @classmethod
    def reset_default_session(cls) -> Session:
        """
        Define and return a new default_session (then broadcast it on the bus)
        """
        # CONSTRUCT, do not deserialize, for the reason get_default_session
        # gives
        with cls._lock:
            sess = cls.session_cls(session_id=DEFAULT_SESSION_ID)
            cls.sessions[DEFAULT_SESSION_ID] = sess
            cls.default_session = sess
            # the unknown keys belong to the session that is gone, as in spec-tools
            cls._extras.clear()
        LOG.info("Default Session reset")
        cls.sync()
        return sess

    @classmethod
    def update(cls, sess: Session, make_default: bool = False) -> Session:
        """Register ``sess`` in the shared store and return the live object.

        @param make_default: DEPRECATED. Rewrites ``sess.session_id`` to
            "default". Set the id on the session instead.
        """
        if not sess:
            raise ValueError("Expected Session and got None")
        if make_default:
            log_deprecation("'make_default' kwarg is deprecated and will be "
                            "removed; set session_id='default' on the session "
                            "(the singleton store syncs default_session by id)",
                            _NEXT_MAJOR_VERSION)
            sess.session_id = "default"
            # do NOT log sess.serialize(): a session can hold passwords and
            # access keys
        return _spec_update(cls, sess)

    @classmethod
    def get(cls, message: Optional[Message] = None) -> Session:
        """
        Get the active session for a given Message

        With no ``message``, the call stack is searched for one, and the
        default session is the result when there is none. The message is
        never modified.
        """
        message = message or dig_for_message()
        if message is None:
            LOG.debug("No message, use default session")
            return cls.get_default_session()
        if message.context.get("session") is None:
            LOG.warning(f"No session context in message:{message.msg_type}")
            LOG.debug(f"Update ovos-bus-client or add `session` to "
                      f"`message.context` where emitted. "
                      f"context={message.context}")
        return _spec_get(cls, message)

    @staticmethod
    def touch(message: Message = None):
        """Update the touch_time of the session of ``message``."""
        SessionManager.get(message).touch()

    ##############################
    # util methods for skill consumption
    @classmethod
    def is_speaking(cls, session: Session = None):
        session = session or SessionManager.get()
        return session.is_speaking

    @classmethod
    def wait_while_speaking(cls, timeout=15, session: Session = None):
        """ wait until audio service reports end of audio output """
        if isinstance(timeout, bool):
            LOG.warning(f"expected timeout in seconds, got boolean '{timeout}', "
                        f"defaulting to 15 seconds")
            timeout = 15

        if not cls.bus:
            LOG.error("SessionManager not connected to bus, can not monitor speech state")
            return

        session = session or SessionManager.get()
        if not cls.is_speaking(session):
            LOG.warning(f"can't 'wait_while_speaking' because "
                        f"session '{session.session_id}' is not currently speaking")
            return

        LOG.debug(f"waiting for session '{session.session_id}' audio output to end with timeout: {timeout}")
        event = Event()
        sessid = session.session_id

        def handle_output_end(msg):
            sess = SessionManager.get(msg)
            if sessid == sess.session_id:
                LOG.debug(f"session: {sessid} audio output ended")
                event.set()

        cls.bus.on("recognizer_loop:audio_output_end", handle_output_end)
        event.wait(timeout=timeout)
        if not event.is_set():
            LOG.warning("waiting for audio output end timed out! not waiting anymore")
        cls.bus.remove("recognizer_loop:audio_output_end", handle_output_end)

    @classmethod
    def is_recording(cls, session: Session = None):
        session = session or SessionManager.get()
        return session.is_recording

    @classmethod
    def wait_while_recording(cls, timeout=45, session: Session = None):
        """ wait until listener service reports end of recording"""
        if not cls.bus:
            LOG.error("SessionManager not connected to bus, can not monitor recording state")
            return

        session = session or SessionManager.get()
        if not cls.is_recording(session):
            return

        event = Event()
        sessid = session.session_id

        def handle_rec_end(msg):
            sess = SessionManager.get(msg)
            if sessid == sess.session_id:
                event.set()

        cls.bus.on("recognizer_loop:record_end", handle_rec_end)
        event.wait(timeout=timeout)
        cls.bus.remove("recognizer_loop:record_end", handle_rec_end)

    @classmethod
    def held_session(cls, session_id: str) -> Optional[Session]:
        """The live Session object this process holds for ``session_id``.

        Every process holds the default session. A named session is
        client-owned (OVOS-SESSION-2 §2.5, §2.2), so the only named session a
        process holds is the one its bus client was built with. Any other
        named id belongs to another client, and the result is None.
        """
        if session_id in (None, DEFAULT_SESSION_ID):
            return cls.get_default_session()
        # The client's own session wins over a registry entry (§2.5). The bus
        # is whatever object the process supplied, and only a real client
        # has a ``session``.
        held = getattr(cls.bus, "session", None)
        if isinstance(held, _SpecSession) and held.session_id == session_id:
            return held
        return cls.sessions.get(session_id)

    ###############################
    # State tracking events
    @classmethod
    def _track_audio_state(cls, message, **flags):
        """Record a client-authoritative audio flag on the session it describes.

        The default session is written through ``update`` (§5.1). A named
        session is written on the object this process holds for that id, if
        it holds one (OVOS-SESSION-2 §2.5).
        """
        sess = cls.get(message)
        for attr, value in flags.items():
            setattr(sess, attr, value)
        cls.update(sess)
        held = cls.held_session(sess.session_id)
        if held is None:
            LOG.debug(f"not tracking audio state for session "
                      f"'{sess.session_id}': it belongs to another client")
        elif held is not sess:
            for attr, value in flags.items():
                setattr(held, attr, value)

    @classmethod
    def handle_recording_start(cls, message):
        """track when a session is recording audio"""
        cls._track_audio_state(message, is_recording=True)

    @classmethod
    def handle_recording_end(cls, message):
        """track when a session stops recording audio"""
        cls._track_audio_state(message, is_recording=False)

    @classmethod
    def handle_audio_output_start(cls, message):
        """track when a session is outputting audio"""
        cls._track_audio_state(message, is_speaking=True)

    @classmethod
    def handle_audio_output_end(cls, message):
        """track when a session stops outputting audio"""
        cls._track_audio_state(message, is_speaking=False)

    @staticmethod
    def merge_intent_context(target: Dict[str, Any],
                             payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """OVOS-CONTEXT-1 §5.3 — apply an ``ovos.session.sync``
        ``intent_context`` payload **entry-by-entry** onto a target map.

        ``target`` is mutated in place and returned:

        - a key mapping to an **entry object** sets or replaces that key;
        - a key mapping to JSON ``null`` **removes** that key;
        - keys absent from the payload are left **unchanged**.
        """
        if not payload:
            return target
        for key, entry in payload.items():
            if entry is None:
                target.pop(key, None)
            elif isinstance(entry, dict):
                target[key] = entry
            else:
                LOG.warning(f"ignoring malformed intent_context entry "
                            f"for key '{key}': {entry!r}")
        return target

    @classmethod
    def handle_session_sync(cls, message=None):
        """Handle an ``ovos.session.sync`` request.

        ``ovos.session.sync`` is a pre-spec topic (OVOS-SESSION-2 §7 defines
        none). The session is read from ``message.data["session"]``, else
        from ``message.context["session"]``:

        - a **default** session (no id, or ``"default"``) is ignored. An
          ``ovos-bus-client`` 1.x stamps its own default session on the
          request that it sends on connect, and no topic pushes a session
          (OVOS-SESSION-2 §2.7);
        - a **named** session that this process holds (:meth:`held_session`)
          gets the OVOS-CONTEXT-1 §5.3 ``intent_context`` merge, in place. A
          named session it does not hold is ignored (§2.2);
        - a **bare** request (no session) is answered with the legacy
          default-session echo, and logs a deprecation warning.
        """
        raw = None
        if message is not None:
            data = getattr(message, "data", None)
            if isinstance(data, dict) and data.get("session") is not None:
                raw = data["session"]
            else:
                ctx = getattr(message, "context", None)
                if isinstance(ctx, dict) and "session" in ctx:
                    raw = ctx["session"]
        if raw is not None:
            try:
                inbound = cls.session_cls.deserialize(raw)
            except MalformedSession as e:
                LOG.warning(f"ignoring malformed ovos.session.sync payload: {e}")
                inbound = None
            if inbound and inbound.session_id == DEFAULT_SESSION_ID:
                LOG.debug("ignoring the default session carried by "
                          "ovos.session.sync")
                return
            if inbound:
                sess = cls.held_session(inbound.session_id)
                payload = inbound.intent_context
                if sess is None:
                    LOG.debug(f"ignoring intent_context sync for unheld "
                              f"session '{inbound.session_id}'")
                    return
                if sess is not inbound and payload:
                    with _CONTEXT_LOCK:
                        if sess.intent_context is None:
                            sess.intent_context = {}
                        cls.merge_intent_context(sess.intent_context, payload)
                    LOG.debug(f"merged intent_context sync for session "
                              f"'{sess.session_id}': {list(payload.keys())}")
                sess.touch()
        else:
            log_deprecation("ovos.session.sync (bare default-session request) "
                            "is a pre-spec surface retired by OVOS-SESSION-2 "
                            "§2.7 and will stop being served",
                            _NEXT_MAJOR_VERSION)
            cls._broadcast_default_session(message)

    # legacy alias
    handle_default_session_request = handle_session_sync


# Graft the bus integration onto the ONE spec-tools registry class (see
# _BusSessionManagerMixin). ``SessionManager`` here is the same object as
# ``ovos_spec_tools.session.SessionManager``.
for _name, _attr in vars(_BusSessionManagerMixin).items():
    if not _name.startswith("__"):
        setattr(_SpecSessionManager, _name, _attr)
# every fold and stamp builds the bus-client Session subclass
_SpecSessionManager.session_cls = Session
SessionManager = _SpecSessionManager
SessionManager.get_default_session()
