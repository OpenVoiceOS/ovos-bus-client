"""A ``None`` override means "not given": the configured value applies."""
import unittest
from unittest.mock import patch

from ovos_bus_client.client.client import MessageBusClient
from ovos_bus_client.conf import (load_gui_message_bus_config,
                                  load_message_bus_config)

WS = {"host": "h.example", "port": 8181, "route": "/core", "ssl": True}
GUI = {"host": "g.example", "port": 18181, "route": "/", "ssl": True}


@patch("ovos_bus_client.conf.Configuration")
class TestSslOverride(unittest.TestCase):
    def test_none_override_uses_configured_ssl(self, cfg):
        cfg.return_value = {"websocket": WS, "gui": GUI}
        self.assertIs(load_message_bus_config(ssl=None).ssl, True)
        self.assertIs(load_gui_message_bus_config(ssl=None).ssl, True)

    def test_explicit_override_wins(self, cfg):
        cfg.return_value = {"websocket": WS, "gui": GUI}
        self.assertIs(load_message_bus_config(ssl=False).ssl, False)
        self.assertIs(load_gui_message_bus_config(ssl=False).ssl, False)
        cfg.return_value = {"websocket": {**WS, "ssl": False}}
        self.assertIs(load_message_bus_config(ssl=True).ssl, True)

    def test_client_url_uses_configured_ssl(self, cfg):
        cfg.return_value = {"websocket": WS}
        client = MessageBusClient()
        self.assertTrue(client.config.ssl)
        self.assertEqual(client.client.url, "wss://h.example:8181/core")


if __name__ == "__main__":
    unittest.main()
