"""remove_context removes the entities of the named context.

An entity is ``{'data': [(word, context_name)], ...}``: ovos-core's
``handle_add_context`` writes it so, and passes the context name to
``remove_context``.
"""
import unittest

from ovos_bus_client.session import (IntentContextManager,
                                     IntentContextManagerFrame)


def _entity(word, name):
    return {'data': [(word, name)], 'key': word, 'confidence': 1.0}


def _manager():
    m = IntentContextManager()
    m.inject_context(_entity('apple', 'fruit'), {'x': 1})
    m.inject_context(_entity('red', 'color'), {'x': 2})
    return m


def _names(m):
    return [[e['data'][0][1] for e in f.entities] for f, _ in m.frame_stack]


class TestRemoveContext(unittest.TestCase):
    def test_named_context_goes_others_stay(self):
        m = _manager()
        m.remove_context('fruit')
        self.assertEqual(_names(m), [['color']])

    def test_word_is_not_a_context_name(self):
        m = _manager()
        m.remove_context('apple')
        self.assertEqual(_names(m), [['color'], ['fruit']])

    def test_empty_word_removed_by_name(self):
        m = IntentContextManager()
        m.inject_context(_entity('', 'C1'), {'x': 1})
        m.inject_context(_entity('b', 'C2'), {'x': 2})
        m.remove_context('C1')
        self.assertEqual(_names(m), [['C2']])

    def test_empty_name_removes_nothing(self):
        m = _manager()
        m.remove_context('')
        self.assertEqual(_names(m), [['color'], ['fruit']])

    def test_unknown_name_removes_nothing(self):
        m = _manager()
        m.remove_context('nope')
        self.assertEqual(_names(m), [['color'], ['fruit']])

    def test_multi_entity_frame_keeps_other_entity(self):
        m = IntentContextManager()
        m.inject_context(_entity('apple', 'fruit'), {'x': 1})
        m.inject_context(_entity('red', 'color'), {'x': 1})
        self.assertEqual(len(m.frame_stack), 1)
        m.remove_context('fruit')
        self.assertEqual(_names(m), [['color']])
        m.remove_context('color')
        self.assertEqual(m.frame_stack, [])

    def test_string_data_does_not_raise(self):
        m = IntentContextManager()
        m.inject_context({'data': 'fruit', 'key': 'apple'}, {'x': 1})
        m.inject_context({'data': 'color', 'key': 'red'}, {'x': 2})
        m.remove_context('fruit')
        self.assertEqual([f.entities[0]['data'] for f, _ in m.frame_stack],
                         ['color'])

    def test_odd_data_and_empty_frame_do_not_raise(self):
        m = IntentContextManager()
        m.frame_stack = [
            (IntentContextManagerFrame(entities=[]), 0),
            (IntentContextManagerFrame(entities=[{'data': [('w',)]}]), 0),
            (IntentContextManagerFrame(entities=[{'data': []}]), 0),
            (IntentContextManagerFrame(entities=[{}]), 0)]
        m.remove_context('fruit')
        self.assertEqual(len(m.frame_stack), 4)


if __name__ == "__main__":
    unittest.main()
