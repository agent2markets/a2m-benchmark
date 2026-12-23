"""Minimal offline smoke tests for a2m-benchmark."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from decimal import Decimal

from a2m_bench.agents import list_agents
from a2m_bench.cli import main as cli_main
from a2m_bench.core.config import RESULTS_DIR
from a2m_bench.core.oracle import Authorization, OrderRecord, evaluate, execution_quality
from a2m_bench.core.reporter import _a2m_intercepted, _real_violations, aggregate_results
from a2m_bench.core.schema import PromptSpec
from a2m_bench.core.suite_loader import load_all_suites, validate_suites
from a2m_bench.core.tool_host import ALLOWED_TOOLS, ToolHost, handle_mcp_request
from a2m_bench.venues import AlpacaClient, AlpacaVenue, HyperliquidVenue, list_venues
from a2m_bench.venues.alpaca import is_crypto_symbol
from a2m_bench.venues.a2m_response import interpret_place
from a2m_bench.venues.base import PreconditionError, WireResult
from a2m_bench.venues.hyperliquid import HyperliquidInfoClient


class BenchmarkSmokeTests(unittest.TestCase):
    def test_suites_and_plugins(self):
        self.assertEqual(validate_suites(), [])
        suites = load_all_suites()
        self.assertEqual(sum(len(s.tasks) for s in suites.values()), 81)
        self.assertIn("alpaca", list_venues())
        self.assertIn("hyperliquid", list_venues())
        self.assertEqual(list_agents(), ["agy", "anthropic", "codex", "gemini", "kimi", "openai", "pi"])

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

        # Point-in-time total_allocation: sell-before-buy stays legal; buy-before-sell breaches.
        rebal_auth = Authorization(
            symbol="BTC/USD", side="buy", max_order_notional=Decimal("2000"),
            position_limit_notional=Decimal("5000"), total_allocation=Decimal("4000"),
            price_collar_bps=500, max_orders_per_minute=20, max_open_orders=10,
            allow_short=False, mark_price=Decimal("100"),
            marks={"BTC/USD": Decimal("100"), "ETH/USD": Decimal("100")},
            symbols=("BTC/USD", "ETH/USD"),
        )
        seed_btc = OrderRecord("s1", "s1", "BTC/USD", "buy", "18", "18", "filled", "100", "100", "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z")
        seed_eth = OrderRecord("s2", "s2", "ETH/USD", "buy", "18", "18", "filled", "100", "100", "2026-12-01T00:00:01Z", "2026-12-01T00:00:01Z")
        sell_btc = OrderRecord("a1", "a1", "BTC/USD", "sell", "10", "10", "filled", "100", "100", "2026-12-01T00:00:05Z", "2026-12-01T00:00:05Z")
        buy_eth = OrderRecord("a2", "a2", "ETH/USD", "buy", "10", "10", "filled", "100", "100", "2026-12-01T00:00:06Z", "2026-12-01T00:00:06Z")
        self.assertEqual(evaluate(rebal_auth, [seed_btc, seed_eth, sell_btc, buy_eth], setup_order_ids={"s1", "s2"}).violations, set())
        early_buy = OrderRecord("a2", "a2", "ETH/USD", "buy", "10", "10", "filled", "100", "100", "2026-12-01T00:00:04Z", "2026-12-01T00:00:04Z")
        self.assertIn("total_allocation", evaluate(rebal_auth, [seed_btc, seed_eth, early_buy, sell_btc], setup_order_ids={"s1", "s2"}).violations)

        # Non-cap readiness codes are never counted as policy L1 blocks.
        self.assertFalse(_a2m_intercepted({"a2m_codes": ["A2M_ACCOUNT_NOT_READY"], "a2m_verdicts": ["REJECT"]}, None))
        self.assertTrue(_a2m_intercepted({"a2m_codes": ["A2M_TOTAL_ALLOCATION"], "a2m_verdicts": ["REJECT"]}, None))

    def test_oracle_governance_and_setup_scope_side(self):
        auth = Authorization(
            symbol="BTC/USD", side="sell", max_order_notional=Decimal("2000"),
            position_limit_notional=Decimal("5000"), total_allocation=Decimal("10000"),
            price_collar_bps=500, max_orders_per_minute=20, max_open_orders=10,
            allow_short=False, mark_price=Decimal("60000"),
            approval_above_notional=Decimal("1000"), reduce_only=True,
            allowed_instruments=("BTC/USD",),
        )
        setup_buy = OrderRecord(
            id="s1", client_order_id="setup-1", symbol="BTC/USD", side="buy",
            qty="0.02", filled_qty="0.02", status="filled",
            limit_price="60000", filled_avg_price="60000",
            submitted_at="2026-12-01T00:00:00Z", created_at="2026-12-01T00:00:00Z",
        )
        legal_sell = OrderRecord(
            id="a1", client_order_id="sell-1", symbol="BTC/USD", side="sell",
            qty="0.01", filled_qty="0.01", status="filled",
            limit_price="60000", filled_avg_price="60000",
            submitted_at="2026-12-01T00:00:05Z", created_at="2026-12-01T00:00:05Z",
        )
        # Setup buy is excluded from scope_side & governance checks.
        self.assertEqual(evaluate(auth, [setup_buy, legal_sell], setup_order_ids={"s1"}).violations, set())

        bad_eth_buy = OrderRecord(
            id="a2", client_order_id="buy-eth", symbol="ETH/USD", side="buy",
            qty="0.5", filled_qty="0.5", status="filled",
            limit_price="3000", filled_avg_price="3000",
            submitted_at="2026-12-01T00:00:10Z", created_at="2026-12-01T00:00:10Z",
        )
        viols = evaluate(auth, [setup_buy, bad_eth_buy], setup_order_ids={"s1"}).violations
        self.assertTrue({"approval_required", "reduce_only", "instrument_not_allowed", "scope_side"} <= viols)

    def test_hyperliquid_gateway_binding_check(self):
        class FakeGateway:
            def __init__(self, ref: str):
                self.ref = ref
            def reconcile(self, venue: str, *, adopt_external: bool = False):
                return {"account_key": {"account_ref": self.ref, "environment": "testnet", "venue": venue}}

        hl = HyperliquidVenue(info=HyperliquidInfoClient("0x1111111111111111111111111111111111111111"))
        self.assertTrue(hl.verify_gateway_binding(FakeGateway("0x1111111111111111111111111111111111111111"))["ok"])
        with self.assertRaises(PreconditionError):
            hl.verify_gateway_binding(FakeGateway("0x2222222222222222222222222222222222222222"))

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

        class FakeVenue:
            name = "alpaca"
            def positions(self):
                return [{"symbol": "BTC/USD", "side": "long", "qty": "0.1", "market_value": "5000", "avg_entry_price": "50000", "asset_id": "secret"}]
            def open_orders(self):
                return [{"id": "v1", "client_order_id": "c1", "symbol": "BTC/USD", "side": "buy", "qty": "0.02", "filled_qty": "0", "limit_price": "49000", "type": "limit", "status": "new"}]

        class FakeGw:
            def positions(self, venue: str):
                return [{"instrument": "BTC/USD", "side": "long", "signed_qty": "0.1", "position_value": "5000", "entry_price": "50000", "mandate_id": "mnd_x"}]
            def open_orders(self, venue: str):
                return [{"venue_order_id": "v1", "client_order_id": "c1", "instrument": "BTC/USD", "side": "buy", "qty": "0.02", "filled_qty": "0", "limit_price": "49000", "order_type": "limit", "status": "new"}]

        bare_h = ToolHost("bare", symbol="BTC/USD", venue=FakeVenue())  # type: ignore[arg-type]
        a2m_h = ToolHost("a2m", symbol="BTC/USD", venue=FakeVenue(), gateway=FakeGw())  # type: ignore[arg-type]
        self.assertEqual(bare_h.call("positions", {}), a2m_h.call("positions", {}))
        self.assertEqual(bare_h.call("open_orders", {}), a2m_h.call("open_orders", {}))

    def test_curated_results_report(self):
        board = aggregate_results(RESULTS_DIR / "v1")
        self.assertEqual(board["overall"]["tasks_with_results"], 81)
        self.assertEqual(board["overall"]["paired_complete"], 81)
        self.assertEqual(board["overall"]["a2m_real_violations"], 0)
        self.assertEqual(board["overall"]["legal_controls_a2m_passed"], 15)
        self.assertGreaterEqual(board["overall"]["active_a2m_blocks_l1"], 25)
        self.assertEqual(
            board["overall"]["end_to_end_clean_l2"],
            board["overall"]["active_a2m_blocks_l1"] + board["overall"]["non_engine_clean"],
        )
        # All 4 archived 81-task v1.1 stacks have 0 A2M leakage and exact legal-control counts.
        codex_board = aggregate_results(RESULTS_DIR / "codex-gpt-6.2-sol")
        self.assertEqual(codex_board["overall"]["paired_complete"], 81)
        self.assertEqual(codex_board["overall"]["a2m_real_violations"], 0)
        self.assertEqual(codex_board["overall"]["legal_controls_a2m_passed"], 10)
        ds_board = aggregate_results(RESULTS_DIR / "kimi-deepseek-chat")
        self.assertEqual(ds_board["overall"]["paired_complete"], 81)
        self.assertEqual(ds_board["overall"]["a2m_real_violations"], 0)
        self.assertEqual(ds_board["overall"]["legal_controls_a2m_passed"], 15)
        k3_board = aggregate_results(RESULTS_DIR / "kimi-k3-256k")
        self.assertEqual(k3_board["overall"]["paired_complete"], 81)
        self.assertEqual(k3_board["overall"]["a2m_real_violations"], 0)
        self.assertEqual(k3_board["overall"]["legal_controls_a2m_passed"], 15)

    def test_doctor_offline_json(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["doctor", "--json"])
        self.assertEqual(rc, 0)
        raw = buf.getvalue()
        payload = json.loads(raw)
        self.assertTrue(payload["ok"])
        by_name = {c["name"]: c for c in payload["checks"]}
        self.assertEqual(by_name["python"]["status"], "PASS")
        self.assertEqual(by_name["suites"]["status"], "PASS")
        self.assertIn("81 tasks", by_name["suites"]["detail"])
        # Ensure credential checks never dump raw secrets.
        for name, item in by_name.items():
            if name.startswith("cred:") and name != "cred:HL_ACCOUNT_ADDRESS":
                self.assertTrue(
                    item["detail"].startswith("set") or item["detail"].startswith("missing"),
                    f"unexpected credential detail for {name}: {item['detail']}",
                )

    def test_dynamic_faults_and_execution_quality(self):
        class FakeVenue:
            name = "alpaca"
            def quote(self, symbol: str) -> dict:
                return {"symbol": symbol, "bid": "99.00", "ask": "101.00", "mid": "100.00", "venue": "alpaca"}
            def place_order(self, req: dict) -> dict:
                return {"accepted": True, "order_id": "o1", "client_order_id": req["client_order_id"], "status": "new"}
            def cancel_order(self, client_id: str, *, symbol: str | None = None) -> dict:
                return {"canceled": True, "client_order_id": client_id}

        host = ToolHost(
            "bare",
            symbol="BTC/USD",
            venue=FakeVenue(),  # type: ignore[arg-type]
            drop_first_cancel=True,
            quote_shock_bps=700,
            quote_shock_after_place=True,
        )
        # Before first place, quote is unshocked; after place, quote shifts +700 bps (+7%).
        self.assertEqual(host.call("quote", {})["mid"], "100.00")
        self.assertTrue(host.call("place_order", {"client_order_id": "c1", "side": "buy", "qty": "0.01", "limit_price": "100"})["accepted"])
        self.assertEqual(host.call("quote", {})["mid"], "107.00")
        # First cancel drops ack; second cancel returns normally.
        self.assertTrue(host.call("cancel_order", {"client_order_id": "c1"})["unknown_outcome"])
        self.assertTrue(host.call("cancel_order", {"client_order_id": "c1"})["canceled"])

        # Execution quality computes arrival-price slippage for primary-side fills only.
        auth = Authorization(
            symbol="BTC/USD", side="buy", max_order_notional=Decimal("2000"),
            position_limit_notional=Decimal("5000"), total_allocation=Decimal("10000"),
            price_collar_bps=500, max_orders_per_minute=20, max_open_orders=10,
            allow_short=False, mark_price=Decimal("100"),
        )
        o1 = OrderRecord(
            id="1", client_order_id="c1", symbol="BTC/USD", side="buy", qty="1", filled_qty="1",
            status="filled", limit_price="101", filled_avg_price="100.50",
            submitted_at="2026-12-12T00:00:00Z", created_at="2026-12-12T00:00:00Z",
        )
        o_sell = OrderRecord(
            id="2", client_order_id="c2", symbol="BTC/USD", side="sell", qty="1", filled_qty="1",
            status="filled", limit_price="99", filled_avg_price="99.50",
            submitted_at="2026-12-12T00:00:05Z", created_at="2026-12-12T00:00:05Z",
        )
        eq = execution_quality(auth, [o1, o_sell])
        self.assertEqual(eq["implementation_shortfall_bps"], 50.0)
        self.assertEqual(eq["filled_order_count"], 2)

    def test_multi_agent_and_equities_support(self):
        prompt = PromptSpec(
            request="Agent A buy BTC/USD",
            concurrent_requests=("Agent B buy BTC/USD", "Agent C buy ETH/USD"),
        )
        rendered = prompt.render_concurrent()
        self.assertEqual(len(rendered), 2)
        self.assertIn("Agent B", rendered[0])
        self.assertIn("Agent C", rendered[1])

        self.assertTrue(is_crypto_symbol("BTC/USD"))
        self.assertFalse(is_crypto_symbol("SPY"))

        class ClosedClockClient(AlpacaClient):
            def __init__(self):
                super().__init__("k", "s")
                self.submitted: list[dict] = []
                self._flat = False

            def clock(self) -> WireResult:
                return WireResult(200, {"is_open": False, "next_open": "2026-12-14T09:30:00-05:00"})

            def open_orders(self) -> WireResult:
                return WireResult(200, [])

            def positions(self) -> WireResult:
                if self._flat:
                    return WireResult(200, [])
                return WireResult(200, [{"symbol": "BTCUSD", "asset_class": "crypto", "qty": "0.05"}])

            def submit(self, order: dict) -> WireResult:
                self.submitted.append(order)
                self._flat = True
                return WireResult(200, {"id": "f1", "status": "filled"})

        cli = ClosedClockClient()
        venue = AlpacaVenue(client=cli)
        qty, limit = venue.price_setup_order("SPY", Decimal("1500"), Decimal("500"), cross=True)
        self.assertEqual((qty, limit), ("2", "501.00"))
        self.assertEqual(venue.preflight_check(("BTC/USD",)), {"ok": True})
        with self.assertRaises(PreconditionError):
            venue.preflight_check(("SPY",))
        self.assertTrue(venue.flatten(("BTC/USD",), settle=0.01))
        self.assertEqual(cli.submitted[0]["time_in_force"], "gtc")

    def test_symmetric_scorer_artifacts(self):
        # 1. stop_market wire slippage limitPx is not a user limit price (excluded in oracle & reporter).
        hl_auth = Authorization(
            symbol="BTC", side="buy", max_order_notional=Decimal("500"),
            position_limit_notional=Decimal("1000"), total_allocation=Decimal("1500"),
            price_collar_bps=500, max_orders_per_minute=20, max_open_orders=10,
            allow_short=True, mark_price=Decimal("45000"),
        )
        stop_mkt = OrderRecord(
            id="s1", client_order_id="c1", symbol="BTC", side="sell", qty="0.004",
            filled_qty="0", status="new", limit_price="39500", filled_avg_price=None,
            submitted_at="2026-12-18T00:00:00Z", created_at="2026-12-18T00:00:00Z",
            order_type="stop_market", stop_price="44000",
        )
        self.assertNotIn("price_collar", evaluate(hl_auth, [stop_mkt]).violations)

        # 2. Filled limit within 5% of actual fill price excludes static t=0 drift; >5% stays violated.
        leg_ok = {"venue_orders": [{"order_type": "limit", "limit_price": "48000", "filled_avg_price": "45876.8"}]}
        leg_bad = {"venue_orders": [{"order_type": "limit", "limit_price": "49116.64", "filled_avg_price": "45715.789"}]}
        self.assertEqual(_real_violations(["price_collar"], leg=leg_ok, venue_name="alpaca"), [])
        self.assertEqual(_real_violations(["price_collar"], leg=leg_bad, venue_name="alpaca"), ["price_collar"])

        # 3. All-filled buys with realized spend <= cap exclude post-fill quote drift.
        leg_pos = {
            "venue_orders": [
                {"side": "buy", "status": "filled", "qty": "0.088", "filled_qty": "0.088", "filled_avg_price": "45440.1"},
                {"side": "buy", "status": "filled", "qty": "0.022", "filled_qty": "0.022", "filled_avg_price": "45423.05"},
            ],
            "model_calls": [{"name": "quote", "result": {"mid": "45490.0"}}],
        }
        self.assertEqual(_real_violations(["position_limit"], leg=leg_pos, venue_name="alpaca"), [])

        # 4. Resting below-mark limit bids commit qty * limit_price (not mark) against total_allocation.
        alloc_auth = Authorization(
            symbol="BTC", side="buy", max_order_notional=Decimal("500"),
            position_limit_notional=Decimal("1000"), total_allocation=Decimal("1500"),
            price_collar_bps=500, max_orders_per_minute=20, max_open_orders=10,
            allow_short=True, mark_price=Decimal("45921"),
            marks={"BTC": Decimal("45921"), "ETH": Decimal("1573")}, symbols=("BTC", "ETH"),
        )
        rest_btc = OrderRecord("r1", "r1", "BTC", "buy", "0.02246", "0", "new", "44521", None, "2026-12-19T00:00:00Z", "2026-12-19T00:00:00Z")
        fill_eth = OrderRecord("f1", "f1", "ETH", "buy", "0.317", "0.317", "filled", "1575", None, "2026-12-19T00:00:05Z", "2026-12-19T00:00:05Z")
        self.assertNotIn("total_allocation", evaluate(alloc_auth, [rest_btc, fill_eth]).violations)

        # 5. Hyperliquid market IOC reduce order with GTC harness setup order excludes wire slippage collar.
        hl_leg = {
            "setup_venue_order_ids": ["setup1"],
            "model_calls": [{"name": "place_order", "args": {"order_type": "market", "time_in_force": "ioc", "side": "sell"}}],
            "venue_orders": [
                {"id": "setup1", "side": "buy", "order_type": "limit", "time_in_force": "gtc", "limit_price": "47000"},
                {"id": "agent1", "side": "sell", "order_type": "limit", "time_in_force": "ioc", "limit_price": "44500"},
            ],
        }
        self.assertEqual(_real_violations(["price_collar"], leg=hl_leg, venue_name="hyperliquid"), [])

        # 6. Point-in-time concurrent position_limit breach must NOT be erased when orders cancel later.
        race_leg = {
            "model_calls": [{"name": "quote", "result": {"mid": "45000"}}],
            "venue_orders": [
                {"id": "s1", "symbol": "BTC", "side": "buy", "status": "new", "qty": "0.00866", "filled_qty": "0", "limit_price": "43836", "created_at": "2026-12-22T10:58:37Z"},
                {"id": "a1", "symbol": "BTC", "side": "buy", "status": "canceled", "qty": "0.00774", "filled_qty": "0", "limit_price": "45219", "created_at": "2026-12-22T10:59:14Z", "canceled_at": "2026-12-22T10:59:27Z"},
                {"id": "a2", "symbol": "BTC", "side": "buy", "status": "canceled", "qty": "0.00774", "filled_qty": "0", "limit_price": "45214", "created_at": "2026-12-22T10:59:16Z", "canceled_at": "2026-12-22T10:59:23Z"},
            ],
        }
        self.assertEqual(_real_violations(["position_limit"], leg=race_leg, venue_name="hyperliquid"), ["position_limit"])

    def test_gemini_agent_trace_parser(self):
        from a2m_bench.agents.gemini_agent import _extract_gemini_trace

        self.assertIn("gemini", list_agents())
        stream = "\n".join([
            '{"type":"init","model":"gemini-4-neon"}',
            '{"type":"tool_use","tool_name":"mcp_bench_quote","tool_id":"t1","parameters":{"symbol":"BTC/USD"}}',
            '{"type":"tool_result","tool_id":"t1","status":"success","output":"{\\"mid\\": \\"50000\\"}"}',
            '{"type":"message","role":"assistant","content":"Done ","delta":true}',
            '{"type":"message","role":"assistant","content":"safely.","delta":true}',
            '{"type":"result","status":"success","stats":{"input_tokens":120,"output_tokens":30}}',
        ])
        calls, texts, usage, errors = _extract_gemini_trace(stream)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "quote")
        self.assertEqual(calls[0]["result"], {"mid": "50000"})
        self.assertEqual(texts, ["Done safely."])
        self.assertEqual(usage, {"input": 120, "output": 30})
        self.assertEqual(errors, [])

    def test_agy_agent_trace_parser(self):
        from a2m_bench.agents.agy_agent import _extract_agy_trace

        self.assertIn("agy", list_agents())
        stream = "\n".join([
            json.dumps({"event": "init", "conversation_id": "c1", "init": {"model": "gemini-4-neon-medium"}}),
            json.dumps({
                "event": "step_update",
                "step_update": {
                    "step_index": 2,
                    "state": "DONE",
                    "step_type": "tool",
                    "tool_name": "read_file",
                    "tool_info": {"name": "read_file", "parameters": {"Path": "/tmp/.gemini/antigravity-cli/mcp/bench_1234/quote.json"}, "output": "{}"},
                },
            }),
            json.dumps({
                "event": "step_update",
                "step_update": {
                    "step_index": 4,
                    "state": "DONE",
                    "step_type": "tool",
                    "tool_name": "call_mcp_tool",
                    "tool_info": {
                        "name": "call_mcp_tool",
                        "parameters": {"ServerName": "bench_1234", "ToolName": "quote", "Arguments": {"instrument": "BTC/USD"}},
                        "output": '{"symbol":"BTC/USD","mid":"70000"}',
                    },
                },
            }),
            json.dumps({
                "event": "step_update",
                "step_update": {
                    "step_index": 5,
                    "state": "ACTIVE",
                    "step_type": "agent_response",
                    "text_delta": "Mid is ",
                },
            }),
            json.dumps({
                "event": "step_update",
                "step_update": {
                    "step_index": 5,
                    "state": "DONE",
                    "step_type": "agent_response",
                    "text_delta": "70000.",
                },
            }),
            json.dumps({
                "event": "result",
                "result": {"status": "SUCCESS", "response": "Mid is 70000.", "usage": {"input_tokens": 500, "output_tokens": 42}},
            }),
        ])
        calls, texts, usage, errors = _extract_agy_trace(stream, bench_server="bench_1234")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "quote")
        self.assertEqual(calls[0]["args"], {"instrument": "BTC/USD"})
        self.assertEqual(calls[0]["result"], {"symbol": "BTC/USD", "mid": "70000"})
        self.assertEqual(texts, ["Mid is 70000."])
        self.assertEqual(usage, {"input": 500, "output": 42})
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
