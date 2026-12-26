"""``from ovos_bus_client import *`` works and ``__all__`` lists names."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestStarImport(unittest.TestCase):
    def test_all_holds_resolvable_names(self):
        code = (
            "import ovos_bus_client as m\n"
            "assert all(isinstance(n, str) for n in m.__all__), m.__all__\n"
            "ns = {}\n"
            "exec('from ovos_bus_client import *', ns)\n"
            "missing = [n for n in m.__all__ if n not in ns]\n"
            "assert not missing, missing\n"
            "print(','.join(m.__all__))\n")
        env = dict(os.environ, PYTHONPATH=ROOT)
        out = subprocess.run([sys.executable, "-c", code], env=env,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(
            out.stdout.strip(),
            "MessageBusClient,AsyncMessageBusClient,GUIWebsocketClient,"
            "GUIMessage,Message,send,client_from_config")


if __name__ == "__main__":
    unittest.main()
