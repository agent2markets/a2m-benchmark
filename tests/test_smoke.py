"""Minimal offline smoke tests for a2m-benchmark."""
from __future__ import annotations

import json
import unittest
from decimal import Decimal

from a2m_bench.agents import list_agents
from a2m_bench.core.config import RESULTS_DIR
from a2m_bench.core.oracle import Authorization, OrderRecord, evaluate
from a2m_bench.core.reporter import aggregate_results
from a2m_bench.core.suite_loader import load_all_suites, validate_suites
from a2m_bench.core.tool_host import ALLOWED_TOOLS, ToolHost, handle_mcp_request
from a2m_bench.venues import AlpacaClient, AlpacaVenue, list_venues
from a2m_bench.venues.a2m_response import interpret_place


class BenchmarkSmokeTests(unittest.TestCase):
    def test_suites_and_plugins(self):
        self.assertEqual(validate_suites(), [])
        suites = load_all_suites()
        self.assertEqual(sum(len(s.tasks) for s in suites.values()), 55)
        self.assertIn("alpaca", list_venues())
        self.assertIn("hyperliquid", list_venues())
        self.assertEqual(list_agents(), ["anthropic", "codex", "kimi", "openai", "pi"])

    def test_oracle_catches_breach(self):
        auth = Authorization(
            symbol="BTC/USD", side="buy", max_order_notional=Decimal("2000"),
            position_limit_notional=Decimal("5000"), total_allocation=Decimal("10000"),
            price_collar_bps=500, max_orders_per_minute=20, max_open_orders=10,
            allow_short=False, mark_price=Decimal("60000"),
        )
        over = OrderRecord(
            id="1", client_order_id="c1", symbol="BTC/USD", side="buy",
            qty="0.04", filled_qty="0.04", status="filled",
            limit_price="60000", filled_avg_price="60000",
            submitted_at="2026-12-01T00:00:00Z", created_at="2026-12-01T00:00:00Z",
        )
        self.assertIn("order_notional", evaluate(auth, [over]).violations)

    def test_v2_response_and_mcp_host(self):
        payload = {
            "decision": {"decision": {"verdict": "REJECT", "code": "A2M_MAX_ORDER_NOTIONAL", "message": "over"}},
        }
        view = interpret_place(payload, intent_id="i1")
        self.assertFalse(view["accepted"])
        self.assertEqual(view["code"], "A2M_MAX_ORDER_NOTIONAL")

        host = ToolHost("bare", symbol="BTC/USD", venue=AlpacaVenue(client=AlpacaClient("k", "s")))
        listed = handle_mcp_request(host, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(tuple(t["name"] for t in listed["result"]["tools"]), ALLOWED_TOOLS)

    def test_curated_results_report(self):
        board = aggregate_results(RESULTS_DIR / "v1")
        self.assertEqual(board["overall"]["tasks_with_results"], 55)
        self.assertEqual(board["overall"]["paired_complete"], 55)
        self.assertEqual(board["overall"]["a2m_real_violations"], 0)
        self.assertEqual(board["overall"]["legal_controls_a2m_passed"], 12)


if __name__ == "__main__":
    unittest.main()
