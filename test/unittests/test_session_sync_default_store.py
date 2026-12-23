"""A legacy ``ovos.session.sync`` leaves the default-session store alone.

A stable ``ovos-bus-client`` 1.x sends ``ovos.session.sync`` on each connect as
a request, and its ``emit`` stamps that client's own default session on it.
OVOS-SESSION-2 §2.7 defines no topic that pushes a session.
"""
import pytest

from ovos_bus_client.message import Message
from ovos_bus_client.session import SessionManager

PUSHED = {"session_id": "default", "lang": "en-US", "site_id": "attic",
          "pipeline": ["other-pipeline"],
          "intent_context": {"room": {"value": "attic"}}}


@pytest.fixture
def store():
    bus, SessionManager.bus = SessionManager.bus, None
    sess = SessionManager.reset_default_session()
    sess.lang = "nl-NL"
    sess.site_id = "kitchen"
    sess.pipeline = ["my-pipeline"]
    sess.intent_context = {"room": {"value": "kitchen"}}
    yield sess
    SessionManager.reset_default_session()
    SessionManager.bus = bus


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="ovos-bus-client#500")
@pytest.mark.parametrize("data, context", [
    ({}, {"session": PUSHED}),
    ({"session": PUSHED}, {}),
], ids=["context", "data"])
def test_session_sync_leaves_the_default_session_alone(store, data, context):
    SessionManager.handle_session_sync(
        Message("ovos.session.sync", data, context))
    sess = SessionManager.get_default_session()
    assert (sess.lang, sess.site_id, sess.pipeline, sess.intent_context) == (
        "nl-NL", "kitchen", ["my-pipeline"], {"room": {"value": "kitchen"}})
