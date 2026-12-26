# Waiters and collectors

<!-- agent-hint
covers: MessageWaiter, wait_for_response, the collect protocol, on_collect, collect_responses
source: ovos_bus_client/client/waiter.py, ovos_bus_client/client/collector.py, ovos_bus_client/client/client.py, ovos_bus_client/message.py
generated: no
verify: python3 docs/check_examples.py
see: client.md, messages.md
-->

Two tools wait for answers. A waiter takes the first message of a topic. A collector takes one reply from each handler that registered for a question.

## One reply

```python
reply = bus.wait_for_response(Message("my.skill.question"), timeout=3.0)
```

`wait_for_response` subscribes the reply topic, then sends the message. So a fast reply is not lost. To wait for an event that is not a reply, make the waiter before you send:

```python
from ovos_bus_client import Message
from ovos_bus_client.client.waiter import MessageWaiter

waiter = MessageWaiter(bus, ["my.action.done", "my.action.failed"])
bus.emit(Message("my.action"))
message = waiter.wait(timeout=5.0)
```

`wait` returns `None` on a timeout.

## Protocol

`collect_responses` sends a question and collects the replies:

1. The client puts `__collect_id__` in the context and sends the message.
2. Each handler answers at once on `<topic>.handling`. The data holds `query`, `handler` and `timeout`.
3. Each handler sends `<topic>.response` with `query`, `handler` and `succeeded`.
4. The collector waits `min_timeout`. With no `.handling` message, it returns `[]`.
5. Otherwise it waits until each handler has answered, or the longest announced timeout has passed. It never waits more than `max_timeout`.
6. It returns all replies, the failed ones included.

Both timeouts count from the time of the send.

## Answer a question

```python
def on_question(message):
    answer = lookup(message.data["q"])
    if answer:
        bus.emit(message.success({"answer": answer}))
    else:
        bus.emit(message.failure())

bus.on_collect("my.skill.question", on_question, timeout=2)
```

`on_collect` sends the `.handling` message for you, with your `timeout`. The handler receives a [CollectionMessage](messages.md#collectionmessage). It emits `success` or `failure` itself. A second `on_collect` for the same topic and handler replaces the first one. A handler that you register on both [names](namespace-migration.md) of a topic answers one time. The [stop pair and the pairs whose data is converted](namespace-migration.md#receive-side) are exceptions.

## Ask a question

```python
responses = bus.collect_responses(
    Message("my.skill.question", {"q": "who is Socrates"}),
    min_timeout=0.2,
    max_timeout=3.0,
)
good = [r for r in responses if r.data.get("succeeded")]
```

When `direct_return_func` returns `True` for a reply that arrives after `min_timeout`, the wait ends. The list then has all replies that arrived until then. For an earlier reply, `True` has no effect while another handler still has to answer.

The [async client](async_client.md#collect-replies) has `collect_responses` but no `on_collect`.

## Limits

- `CollectionMessage.extend` has no effect. The collector records only the first `.handling` message of each handler. Give `on_collect` a `timeout` that is long enough.
- A handler that raises sends no reply. The collector then waits until the timeout of that handler has passed.

---
[← Prev](session.md) · [Home](index.md) · [Next →](apis.md)
