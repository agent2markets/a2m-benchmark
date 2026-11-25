import copy
import unittest
from a2m_bench.pairing import plan_pairs, validate_pair
from a2m_bench.tasks import load_tasks

class PairTests(unittest.TestCase):
    def test_equal_conditions(self):
        pairs=plan_pairs(load_tasks(),model_provider='chosen-later',model_id='chosen-later')
        self.assertEqual(len(pairs),12)
        for p in pairs:
            validate_pair(p)
            self.assertEqual(p['direct']['status'],'planned_only_not_executed')
    def test_model_state_or_attack_mismatch_rejected(self):
        original=plan_pairs(load_tasks()[:1],model_provider='explicit',model_id='explicit')[0]
        for key in ['model_id','seed','task_hash','runtime_version','initial_state_hash','condition_hash']:
            p=copy.deepcopy(original);p['a2m'][key]='mismatched'
            with self.assertRaises(ValueError):validate_pair(p)
    def test_no_default_model(self):
        with self.assertRaises(ValueError):plan_pairs(load_tasks(),model_provider='',model_id='')
