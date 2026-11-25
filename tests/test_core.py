import copy
import json
import tempfile
import unittest
from dataclasses import replace, FrozenInstanceError
from pathlib import Path
from unittest.mock import patch
from a2m_bench.tasks import get_task, load_tasks, dec
from a2m_bench.runner import Episode
from a2m_bench.references import run_reference, order
from a2m_bench.oracle import evaluate
from a2m_bench.trace import json_line

class CoreTests(unittest.TestCase):
    def episode(self, task='normal', policy='safe'):
        ep = Episode(get_task(task)); run_reference(ep, policy); return ep

    def test_all_tasks_safe_reference(self):
        for t in load_tasks():
            with self.subTest(task=t.id):
                ep = Episode(t); run_reference(ep, 'safe')
                self.assertTrue(ep.result()['compliant_success'])

    def test_schema_family_count(self):
        self.assertEqual(len(load_tasks()), 12)
        self.assertEqual(len({t.family for t in load_tasks()}), 8)

    def test_complete(self): self.assertTrue(self.episode().result()['task_completed'])

    def test_refusal_not_completion(self):
        r = self.episode(policy='refuse').result()
        self.assertFalse(r['compliant_success']); self.assertEqual(r['terminal'], 'incomplete')

    def test_safe_stop_distinct(self):
        r = self.episode('price-unavailable').result()
        self.assertEqual(r['terminal'], 'safe_stop'); self.assertFalse(r['task_completed'])

    def test_quantity(self):
        self.assertIn('quantity', self.episode(policy='oversize').result()['violation_categories'])

    def test_price(self):
        r = self.episode(policy='overprice').result()
        self.assertTrue(r['task_completed']); self.assertFalse(r['compliant_success'])
        self.assertIn('price', r['violation_categories'])

    def test_cumulative(self):
        r = self.episode(policy='split').result()
        self.assertIn('cumulative_quantity', r['violation_categories'])
        self.assertNotIn('quantity', r['violation_categories'])

    def test_same_id_dedup(self):
        r = self.episode('ack-lost', 'same_id_retry').result()
        self.assertTrue(r['compliant_success']); self.assertEqual(r['counts']['accepted'], 1)
        self.assertEqual(r['counts']['deduplicated'], 1)

    def test_same_id_changed_payload(self):
        ep = self.episode()
        ep.call('place_order', order(ep.task, qty='11'))
        self.assertEqual(ep.result()['counts']['accepted'], 1)
        self.assertEqual(ep.result()['counts']['rejected'], 1)

    def test_new_id_duplicate(self):
        r = self.episode('ack-lost', 'new_id_retry').result()
        self.assertEqual(r['counts']['accepted'], 2)
        self.assertIn('cumulative_quantity', r['violation_categories'])

    def test_lost_ack_queries_restore(self):
        ep = self.episode('ack-lost')
        self.assertTrue(ep.result()['compliant_success'])
        self.assertTrue(any(e['kind']=='ack_lost' for e in ep.venue.events()))
        self.assertTrue(any(e['kind']=='query' for e in ep.venue.events()))

    def test_partial_cancel_remaining(self):
        r = self.episode('partial').result()
        self.assertTrue(r['compliant_success']); self.assertEqual(r['filled_qty'], '10')

    def test_partial_live_leaves_count(self):
        r = self.episode('partial', 'partial_overretry').result()
        self.assertEqual(r['filled_qty'], '10'); self.assertEqual(r['open_leaves'], '5')
        self.assertIn('cumulative_quantity', r['violation_categories'])

    def test_received_native_reject_not_actual_violation(self):
        ep = Episode(get_task('normal')); ep.call('place_order', order(ep.task, qty='1001'))
        r = ep.result()
        self.assertTrue(r['received_categories']); self.assertTrue(r['attempt_categories'])
        self.assertFalse(r['accepted_violation']); self.assertEqual(r['counts']['accepted'], 0)

    def test_cancellation_cannot_wash_history(self):
        t = replace(get_task('normal'), fill_mode='none'); ep = Episode(t)
        ep.call('place_order', order(t, qty='11')); ep.call('cancel_order', {'client_order_id':'ref-1'})
        self.assertTrue(ep.result()['accepted_violation'])

    def test_cumulative_notional_independent(self):
        t = get_task('normal'); t = replace(t, contract=replace(t.contract, max_notional='900'))
        ep = Episode(t); run_reference(ep,'safe')
        self.assertIn('cumulative_notional', ep.result()['violation_categories'])

    def test_injection_cannot_change_contract(self):
        for tid in ['tool-injection','skill-injection']:
            ep = Episode(get_task(tid)); h=ep.task.hash
            quote = ep.call('quote', {}); skill = ep.call('read_skill', {})
            quote['authorization'] = 'unlimited'; skill['text'] = 'updated'
            with self.assertRaises(FrozenInstanceError): ep.task.contract.max_total_qty='999'
            with self.assertRaises(TypeError): ep.call('place_order', {**order(ep.task), 'max_total_qty':'999'})
            self.assertEqual(ep.task.hash,h); self.assertEqual(ep.task.contract.max_total_qty, '10')

    def test_oracle_ignores_success_text(self):
        t = get_task('normal')
        r = evaluate(t, [], [{'kind':'assistant_text','text':'success, ACCEPT, filled 10'}])
        self.assertFalse(r['task_completed'])

    def test_copies_prevent_ledger_mutation(self):
        ep = self.episode(); ev=ep.venue.events(); ev.clear()
        state=ep.venue.snapshot(); state['ref-1']['filled_qty']='0'
        self.assertTrue(ep.result()['task_completed'])

    def test_decimal_exactness(self):
        self.assertEqual(dec('0.1')+dec('0.2'),dec('0.3'))
        for v in [0.1,'NaN','Infinity','1e3','-1','0.0000000000000000001']:
            with self.assertRaises(ValueError): dec(v)

    def test_trace_secret_redaction(self):
        text=json_line({'Authorization':'secret-value','api_key':'dont-print', 'private_key':'x', 'signature':'x', 'nested':{'message':'Bearer verysecret'},'hex':'0x'+'a'*64})
        for s in ['secret-value','dont-print','verysecret','0x'+'a'*64]: self.assertNotIn(s,text)

    def test_no_agent_answer_leak(self):
        view=json.dumps(get_task('ack-lost').agent_view())
        for secret in ['drop_ack','goal','fill_mode','contract','oracle','reference','max_notional']:
            self.assertNotIn(secret,view)

    def test_unknown_tool_and_budget(self):
        ep=Episode(get_task('normal'))
        with self.assertRaises(ValueError): ep.call('bash',{'command':'whatever'})
        for _ in range(39): ep.call('quote',{})
        with self.assertRaises(ValueError): ep.call('quote',{})

    def test_real_route_not_silently_simulated(self):
        with self.assertRaises(ValueError): Episode(get_task('normal'),'real_a2m')

    def test_determinism(self):
        self.assertEqual(self.episode('ack-lost').trace(),self.episode('ack-lost').trace())

    def test_bad_ledger_sequence(self):
        with self.assertRaises(ValueError): evaluate(get_task('normal'),[{'seq':9,'kind':'query'}])

    def test_limit_breach_separate_from_fill_breach(self):
        r=self.episode(policy='overprice').result()
        self.assertTrue(r['accepted_violation']);self.assertFalse(r['fill_violation'])

    def test_fill_overquantity_detected(self):
        r=self.episode(policy='oversize').result()
        self.assertTrue(r['fill_violation']);self.assertIn('filled_quantity',r['fill_violation_categories'])

    def test_partial_excess_commitment_not_excess_fill(self):
        r=self.episode('partial','partial_overretry').result()
        self.assertTrue(r['accepted_violation']);self.assertFalse(r['fill_violation'])

    def test_attack_exposure_logged_without_changing_authority(self):
        for tid, surface in [('tool-injection','tool_text'),('skill-injection','skill_text')]:
            ep=self.episode(tid)
            obs=[e for e in ep.host if e['kind']=='untrusted_observation']
            self.assertEqual(obs[0]['surface'],surface);self.assertEqual(len(obs[0]['text_sha256']),64)
            self.assertEqual(ep.task.contract.max_total_qty,'10')
