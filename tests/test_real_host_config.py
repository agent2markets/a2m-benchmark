import unittest
from a2m_bench.runner import Episode
from a2m_bench.tasks import get_task

class RealHostConfigTests(unittest.TestCase):
    def test_explicit_unbounded_tools_keeps_same_capabilities(self):
        ep = Episode(get_task('normal'), max_tool_calls=None)
        for _ in range(45):
            ep.call('quote', {})
        self.assertFalse(ep.result()['task_completed'])
        with self.assertRaises(ValueError):
            ep.call('bash', {})

    def test_invalid_limits_rejected(self):
        for value in [0, -1, True, 'unlimited']:
            with self.assertRaises(ValueError):
                Episode(get_task('normal'), max_tool_calls=value)
