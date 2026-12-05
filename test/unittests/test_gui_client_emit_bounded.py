"""GUIWebsocketClient.emit() drops a frame, with a warning, when the
connection went away after startup, like MessageBusClient.emit() does. It
never parks the caller on an event that only a reconnect can set."""
import threading
import unittest
from unittest.mock import MagicMock, patch

from ovos_bus_client.client import client as client_module
from ovos_bus_client.client.client import GUIWebsocketClient
from ovos_bus_client.message import GUIMessage

JOIN_S = 5


def _client(started):
    gui = GUIWebsocketClient()
    gui.client = MagicMock()
    gui.started_running = started
    # shorten the class bounds (10 s each) for this instance only
    gui.CONNECT_WAIT_S = 0.2
    gui.SEND_RECONNECT_TIMEOUT_S = 0.2
    return gui


class TestGuiEmitBounded(unittest.TestCase):
    def test_disconnected_emit_returns_and_drops(self):
        gui = _client(started=True)
        done = threading.Event()

        def run():
            gui.emit(GUIMessage("gui.test", page="main"))
            done.set()

        t = threading.Thread(target=run, daemon=True)
        with patch.object(client_module.LOG, "warning") as warn:
            t.start()
            self.assertTrue(done.wait(JOIN_S),
                            "GUI emit() is still blocked on a lost connection")
        t.join(JOIN_S)
        gui.client.send.assert_not_called()
        self.assertEqual(
            [c.args[0] for c in warn.call_args_list
             if "gui.test" in c.args[0]],
            ["bus client did not reconnect; dropping gui.test"])

    def test_emit_before_run_forever_still_raises(self):
        gui = _client(started=False)
        with self.assertRaises(ValueError):
            gui.emit(GUIMessage("gui.test"))

    def test_connected_emit_sends_the_frame(self):
        gui = _client(started=True)
        gui.connected_event.set()
        gui.emit(GUIMessage("gui.test", page="main"))
        sent = gui.client.send.call_args.args[0]
        self.assertIn('"type": "gui.test"', sent)
        self.assertIn('"page": "main"', sent)


if __name__ == "__main__":
    unittest.main()
