from websocket import create_connection

from ovos_config.config import Configuration
from ovos_bus_client.client import MessageBusClient
from ovos_bus_client.message import Message


def send(message_to_send: str, data_to_send: dict = None):
    """Open a connection to the configured bus, send one message, close.

    Args:
        message_to_send (str): message type
        data_to_send (dict): message data
    """
    data_to_send = data_to_send or {}

    config = Configuration().get("websocket")
    url = MessageBusClient.build_url(
        config.get("host"),
        config.get("port"),
        config.get("route"),
        config.get("ssl")
    )

    ws = create_connection(url)
    packet = Message(message_to_send, data_to_send).serialize()
    ws.send(packet)
    ws.close()
