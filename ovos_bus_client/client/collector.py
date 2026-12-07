# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

from queue import Queue
from threading import Lock, Event
from uuid import uuid4
import time

from ovos_spec_tools.messages import NamespaceTranslator

# Both migration directions on: the counterpart is a property of the map,
# not of the flags of one client.
_MIGRATION = NamespaceTranslator(modernize=True, emit_legacy=True)


def namespace_counterpart(topic):
    """The other spelling of a migrated ``topic``, or None."""
    counterparts = _MIGRATION.counterpart_topics(topic)
    return counterparts[0] if counterparts else None


class MessageCollector:
    """Send a message and collect the responses of every handler.

    Waits ``min_timeout`` seconds for handlers to register, then until each
    registered handler answered or its own timeout passed, and never longer
    than ``max_timeout``. ``direct_return_func`` gets each response and ends
    the wait early when it returns True.
    """
    def __init__(self, bus, message,
                 min_timeout, max_timeout,
                 direct_return_func=None):
        self.lock = Lock()
        self.bus = bus
        self.min_timeout = min_timeout
        self.max_timeout = max_timeout
        self.direct_return_func = direct_return_func or (lambda msg: False)

        self.collect_id = str(uuid4())
        self.handlers = {}
        self.responses = {}
        self.all_collected = Event()
        self.message = message
        self.message.context['__collect_id__'] = self.collect_id
        self._start_time = 0

        self.on_response_callback = None
        self.queue = Queue()
        # a handler on the other spelling of a migrated topic answers there
        self._counterpart = namespace_counterpart(message.msg_type)

    def __iter__(self):
        return self

    def __next__(self):
        msg = self.queue.get()
        if msg is not None:
            return msg
        self.queue.put(None)  # later calls end the iteration too
        raise StopIteration

    def on_response(self, callback_func):
        self.on_response_callback = callback_func

    def _register_handler(self, msg):
        """Record a handler that announced itself with a ``.handling`` message."""
        handler_id = msg.data['handler']
        timeout = msg.data['timeout']
        with self.lock:
            if (msg.data['query'] == self.collect_id and
                    handler_id not in self.handlers):
                previous_timeout = self.handlers.get(handler_id, 0)
                self.handlers[handler_id] = previous_timeout + timeout

    def _receive_response(self, msg):
        """Record the ``.response`` message of a handler."""
        with self.lock:
            if msg.data['query'] == self.collect_id:
                if (self._counterpart and
                        msg.data['handler'] in self.responses):
                    return  # the same answer on the other spelling
                self.queue.put(msg)
                self.responses[msg.data['handler']] = msg
                self.handlers[msg.data['handler']] = 0  # Reset timeout
                all_collected = len(self.responses) == len(self.handlers)
                if (all_collected or self.direct_return_func(msg)):
                    self.all_collected.set()

        if self.on_response_callback:
            self.on_response_callback(msg)

    def _spellings(self):
        """The topics a handler may answer on: the request's own, then its counterpart."""
        if self._counterpart:
            return [self.message.msg_type, self._counterpart]
        return [self.message.msg_type]

    def start(self):
        """Send the request and wait ``min_timeout`` for handlers to register."""
        for msg_type in self._spellings():
            self.bus.on(msg_type + '.handling', self._register_handler)
            self.bus.on(msg_type + '.response', self._receive_response)
        self.bus.emit(self.message)
        self.start_time = time.monotonic()

        time.sleep(self.min_timeout)

    def collect(self):
        """Send the request and return the list of responses."""
        self.start()
        if self.handlers:
            result = self._wait_for_registered_handlers()
        else:
            result = []
            self.queue.put(None)

        self.shutdown()
        return result

    def wait(self):
        """Wait for timeout or for all handlers to respond."""
        self._wait_for_registered_handlers()

    def _wait_for_registered_handlers(self):
        # The event can be set already: the first handler can answer before
        # the others register.
        # TODO: check early return criteria
        with self.lock:
            all_collected = len(self.responses) == len(self.handlers)
            if not all_collected:
                self.all_collected.clear()

        time_waited = self.min_timeout
        remaining_timeout = max(self.handlers.values()) - time_waited
        while remaining_timeout > 0.0 and time_waited < self.max_timeout:
            if self.all_collected.wait(timeout=0.1):
                break

            time_waited += 0.1
            remaining_timeout = max(self.handlers.values()) - time_waited

        self.queue.put(None)
        return list(self.responses.values())

    def shutdown(self):
        """Remove the listeners and the response callback."""
        for msg_type in self._spellings():
            self.bus.remove(msg_type + '.handling', self._register_handler)
            self.bus.remove(msg_type + '.response', self._receive_response)
        self.on_response_callback = None
