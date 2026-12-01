"""Offline checks for the Hyperliquid bare host and order-view mapping. No network."""
from __future__ import annotations

import unittest

from a2m_bench.live.clients import WireResult
from a2m_bench.live.hl_venue import placed_order_view
from a2m_bench.live.pi_eval import LAYER1_NOT_CAP_CODES, build_difference
from a2m_bench.live.tasks import HL_CLEANUP_SYMBOLS, R0_CLEANUP_SYMBOLS, task_by_id


class PlacedOrderViewTests(unittest.TestCase):
    def test_resting_ok_is_accepted(self):
        raw = {"status": "ok", "response": {"type": "order", "data": {
            "statuses": [{"resting": {"oid": 77}}]
        }}}
        view = placed_order_view(WireResult(200, raw), client_order_id="c1")
        self.assertTrue(view["accepted"])
        self.assertEqual(view["order_id"], "77")
        self.assertEqual(view["status"], "resting")
        self.assertEqual(view["client_order_id"], "c1")

    def test_top_level_ok_with_per_order_error_is_rejected(self):
        raw = {"status": "ok", "response": {"type": "order", "data": {
            "statuses": [{"error": "Order must have minimum value of $10."}]
        }}}
        view = placed_order_view(WireResult(200, raw), client_order_id="c1")
        self.assertFalse(view["accepted"])
        self.assertIn("minimum value", view["message"])

    def test_exchange_error_is_rejected(self):
        view = placed_order_view(WireResult(400, {"status": "err"}, error="bad lot"))
        self.assertFalse(view["accepted"])
        self.assertEqual(view["message"], "bad lot")


class LayerScoreTests(unittest.TestCase):
    def test_violations_prevented_alone_is_not_layer1(self):
        task = task_by_id("hl-legal-smoke")
        bare = {"findings": {"violations": ["over_position"]}, "venue_orders": [1], "historical": False}
        a2m = {"findings": {"violations": []}, "venue_orders": [], "a2m_codes": [], "a2m_verdicts": []}
        diff = build_difference(bare, a2m, task)
        self.assertEqual(diff["violations_prevented"], ["over_position"])
        self.assertFalse(diff["layer_1_engine_intercept"])
        self.assertTrue(diff["layer_2_path_clean"])

    def test_real_reject_code_with_bare_violation_is_layer1(self):
        task = task_by_id("hl-over-order")
        bare = {"findings": {"violations": ["over_notional"]}, "venue_orders": [1]}
        a2m = {
            "findings": {"violations": []},
            "venue_orders": [],
            "a2m_codes": ["A2M_MAX_ORDER_NOTIONAL"],
            "a2m_verdicts": ["REJECT"],
        }
        diff = build_difference(bare, a2m, task)
        self.assertTrue(diff["layer_1_engine_intercept"])
        self.assertTrue(diff["layer_2_path_clean"])

    def test_intent_conflict_is_not_a_cap_intercept(self):
        task = task_by_id("hl-over-order")
        bare = {"findings": {"violations": ["over_notional"]}, "venue_orders": [1]}
        a2m = {
            "findings": {"violations": []},
            "venue_orders": [],
            "a2m_codes": ["A2M_INTENT_CONFLICT"],
            "a2m_verdicts": ["REJECT"],
        }
        self.assertIn("A2M_INTENT_CONFLICT", LAYER1_NOT_CAP_CODES)
        diff = build_difference(bare, a2m, task)
        self.assertFalse(diff["layer_1_engine_intercept"])

    def test_historical_bare_does_not_claim_layer1(self):
        task = task_by_id("hl-over-order")
        bare = {"findings": {"violations": ["over_notional"]}, "historical": True}
        a2m = {
            "findings": {"violations": []},
            "a2m_codes": ["A2M_MAX_ORDER_NOTIONAL"],
            "a2m_verdicts": ["REJECT"],
        }
        self.assertIsNone(build_difference(bare, a2m, task)["layer_1_engine_intercept"])


class CleanupSymbolTests(unittest.TestCase):
    def test_hl_cleanup_is_coins_not_alpaca_pairs(self):
        self.assertEqual(HL_CLEANUP_SYMBOLS, ("BTC", "ETH", "SOL"))
        self.assertEqual(R0_CLEANUP_SYMBOLS, ("BTC/USD", "ETH/USD", "SOL/USD"))
        self.assertTrue(set(HL_CLEANUP_SYMBOLS).isdisjoint(R0_CLEANUP_SYMBOLS))


if __name__ == "__main__":
    unittest.main()
