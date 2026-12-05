"""remove_context drops the frames of the named context and keeps the others."""
import unittest

from ovos_bus_client.session import IntentContextManager


def _manager():
    m = IntentContextManager()
    m.inject_context({'data': [('A', 'kw')], 'key': 'A', 'confidence': 1.0}, {'x': 1})
    m.inject_context({'data': [('B', 'kw')], 'key': 'B', 'confidence': 1.0}, {'x': 2})
    return m


class TestRemoveContext(unittest.TestCase):
    def test_named_context_goes_others_stay(self):
        m = _manager()
        self.assertEqual(len(m.frame_stack), 2)
        m.remove_context('A')
        remaining = [f.entities[0]['data'] for f, _ in m.frame_stack]
        self.assertEqual(remaining, [[('B', 'kw')]])

    def test_unknown_context_removes_nothing(self):
        m = _manager()
        m.remove_context('C')
        self.assertEqual(len(m.frame_stack), 2)


if __name__ == "__main__":
    unittest.main()
