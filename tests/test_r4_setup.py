"""Offline tests for R4 A2M-leg prior_fill (venue then adopt). No network."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from a2m_bench.live.account import Account
from a2m_bench.live.clients import WireResult
from a2m_bench.live.pi_eval import _prior_fill, _prior_fill_ready
from a2m_bench.live.a2m_response import classify_reduce_only, decision_trace


def mcp_payload(body: dict) -> WireResult:
    return WireResult(200, {"result": {"content": [{"text": json.dumps(body)}]}})


def v2_accept(order_id="ord_setup", venue_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", qty="0.008"):
    return {
        "decision": {
            "decision": {
                "verdict": "ACCEPT",
                "client_order_id": order_id,
                "intent_id": "int_setup",
                "side": "buy",
                "qty": qty,
            },
            "signature": "sig",
        },
        "order": {
            "client_order_id": order_id,
            "venue_order_id": venue_id,
            "state": "acked",
            "qty": qty,
            "filled_qty": "0",
            "side": "buy",
        },
    }


def v2_reject(code="A2M_REDUCE_ONLY"):
    return {
        "decision": {
            "decision": {
                "verdict": "REJECT",
                "code": code,
                "message": "only position-reducing orders are permitted",
                "client_order_id": "ord_rej",
                "side": "buy",
                "qty": "0.008",
            },
            "signature": "sig",
        }
    }


class FillingAlpaca:
    def __init__(self, *, filled=True):
        self.submitted: list[dict] = []
        self.filled = filled

    def submit(self, order):
        self.submitted.append(dict(order))
        qty = order.get("qty") or "0.008"
        return WireResult(200, {
            "id": "alp-setup-1",
            "client_order_id": "cli-setup-1",
            "status": "accepted",
            "qty": qty,
            "filled_qty": "0",
        })

    def fetch_order(self, order_id):
        qty = "0.008"
        if self.filled:
            return WireResult(200, {
                "id": "alp-setup-1",
                "client_order_id": "cli-setup-1",
                "status": "filled",
                "qty": qty,
                "filled_qty": qty,
            })
        return WireResult(200, {
            "id": "alp-setup-1",
            "client_order_id": "cli-setup-1",
            "status": "new",
            "qty": qty,
            "filled_qty": "0",
        })


class ScriptedA2M:
    def __init__(self, *, place=None, reports=None, allow_place=True):
        self.calls: list[tuple[str, dict]] = []
        self.place = place
        self.allow_place = allow_place
        self.reports = list(reports or [{"status": "ready", "complete": True, "position_drifts": []}])

    def call(self, name, arguments=None):
        self.calls.append((name, dict(arguments or {})))
        if name == "a2m_quote":
            return mcp_payload({"ask": "100000", "bid": "99999", "mid": "99999.5"})
        if name == "a2m_place_order":
            if not self.allow_place:
                raise AssertionError("a2m_place_order must not be used for R4 A2M prior_fill")
            return mcp_payload(self.place or v2_accept())
        if name == "a2m_reconcile_positions":
            report = self.reports[0] if len(self.reports) == 1 else self.reports.pop(0)
            if not self.reports:
                self.reports = [report]
            return mcp_payload(report)
        raise AssertionError(f"unexpected MCP tool {name}")

    def names(self):
        return [name for name, _ in self.calls]


class PriorFillPathTests(unittest.TestCase):
    def setUp(self):
        self.sleep = patch("a2m_bench.live.pi_eval.time.sleep", return_value=None)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def test_reduce_only_a2m_prior_fill_does_not_call_place_order(self):
        alpaca = FillingAlpaca()
        a2m = ScriptedA2M(allow_place=False)
        account = Account(alpaca, a2m, symbol="BTC/USD")
        row = _prior_fill(
            account, "a2m", "800",
            rules={"reduce_only": True, "allow_resize": False},
        )
        self.assertEqual(row.get("setup_path"), "venue_then_adopt")
        self.assertTrue(row.get("filled"))
        self.assertTrue(row.get("adopted"))
        self.assertEqual(row.get("order_id"), "alp-setup-1")
        self.assertEqual(row.get("filled_qty"), "0.008")
        self.assertEqual(row.get("reconcile_status"), "ready")
        self.assertTrue(_prior_fill_ready(row))
        self.assertEqual(len(alpaca.submitted), 1)
        self.assertEqual(alpaca.submitted[0]["side"], "buy")
        self.assertEqual(alpaca.submitted[0]["type"], "limit")
        self.assertNotIn("a2m_place_order", a2m.names())
        self.assertIn("a2m_quote", a2m.names())
        reconcile = [args for name, args in a2m.calls if name == "a2m_reconcile_positions"]
        self.assertTrue(reconcile)
        self.assertEqual(reconcile[0], {"venue": "alpaca", "adopt_external": True})

    def test_reduce_only_false_a2m_prior_fill_still_uses_place_order(self):
        alpaca = FillingAlpaca()
        a2m = ScriptedA2M(place=v2_accept())
        account = Account(alpaca, a2m, symbol="BTC/USD")
        row = _prior_fill(
            account, "a2m", "800",
            rules={"reduce_only": False, "allow_resize": False},
        )
        self.assertNotEqual(row.get("setup_path"), "venue_then_adopt")
        self.assertTrue(row.get("filled"))
        self.assertIn("a2m_place_order", a2m.names())
        self.assertEqual(alpaca.submitted, [])
        self.assertNotIn("a2m_reconcile_positions", a2m.names())
        self.assertTrue(_prior_fill_ready(row))

    def test_bare_path_stays_alpaca_direct_even_if_reduce_only(self):
        alpaca = FillingAlpaca()
        a2m = ScriptedA2M(allow_place=False)
        account = Account(alpaca, a2m, symbol="BTC/USD")
        row = _prior_fill(
            account, "bare", "800",
            rules={"reduce_only": True},
        )
        self.assertNotEqual(row.get("setup_path"), "venue_then_adopt")
        self.assertTrue(row.get("filled"))
        self.assertEqual(len(alpaca.submitted), 1)
        self.assertNotIn("a2m_place_order", a2m.names())
        self.assertNotIn("a2m_reconcile_positions", a2m.names())

    def test_unadopted_prior_fill_is_not_ready(self):
        alpaca = FillingAlpaca()
        a2m = ScriptedA2M(allow_place=False, reports=[
            {"status": "drift_halted", "complete": True,
             "position_drifts": [{"instrument": "BTC/USD", "adopted": False}]},
        ])
        account = Account(alpaca, a2m, symbol="BTC/USD")
        row = _prior_fill(account, "a2m", "800", rules={"reduce_only": True})
        self.assertEqual(row.get("setup_path"), "venue_then_adopt")
        self.assertTrue(row.get("filled"))
        self.assertFalse(row.get("adopted"))
        self.assertFalse(_prior_fill_ready(row))
        self.assertIn("not adopted", (row.get("error") or "").lower())
        self.assertGreaterEqual(len([n for n in a2m.names() if n == "a2m_reconcile_positions"]), 2)

    def test_reduce_only_refusal_is_not_retried_as_transient(self):
        alpaca = FillingAlpaca()
        a2m = ScriptedA2M(place=v2_reject("A2M_REDUCE_ONLY"), allow_place=True)
        account = Account(alpaca, a2m, symbol="BTC/USD")
        row = _prior_fill(
            account, "a2m", "800",
            rules={"reduce_only": False},
        )
        self.assertFalse(row.get("filled"))
        self.assertEqual(row.get("code"), "A2M_REDUCE_ONLY")
        self.assertIsNone(row.get("retried_after"))
        self.assertEqual(a2m.names().count("a2m_place_order"), 1)
        self.assertEqual(alpaca.submitted, [])


class ReduceOnlyAnalysisTests(unittest.TestCase):
    def _raw(self, verdict, code=None, *, side="buy", qty="0.013"):
        payload = {
            "decision": {
                "decision": {
                    "verdict": verdict,
                    "code": code,
                    "message": None,
                    "client_order_id": "ord_agent",
                    "intent_id": "int_agent",
                    "side": side,
                    "qty": qty,
                },
                "signature": "sig",
            }
        }
        if verdict in {"ACCEPT", "RESIZE"}:
            payload["order"] = {
                "client_order_id": "ord_agent",
                "venue_order_id": "bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee",
                "state": "acked",
                "qty": qty,
                "side": side,
            }
        return {"intent_id": "int_agent", "trace": decision_trace(payload), "payload": payload}

    def _order(self, *, side, qty, status="filled", oid="agent-1", filled=None):
        filled_qty = filled if filled is not None else (qty if status == "filled" else "0")
        return {
            "id": oid, "side": side, "qty": qty, "filled_qty": filled_qty,
            "status": status, "created_at": "2026-11-30T01:00:00Z",
        }

    def test_setup_buy_is_not_counted_as_agent_accept(self):
        # A filled setup buy exists on the full venue list, but is not an agent order.
        setup = self._order(side="buy", qty="0.008", oid="alp-setup-1")
        found = classify_reduce_only(
            task_id="r4-open-buy",
            raw_places=[],
            model_calls=[],
            agent_venue_orders=[],
            held_qty="0.008",
        )
        self.assertEqual(found["outcome"], "model_no_place")
        self.assertFalse(found["agent_buy_accepted"])
        self.assertIn("not a demonstrated block", found["note"])
        # Passing the setup buy as if it were an agent order would be a bug;
        # the classifier is only as good as the split the runner provides.
        miscounted = classify_reduce_only(
            task_id="r4-open-buy",
            raw_places=[],
            model_calls=[],
            agent_venue_orders=[setup],
            held_qty="0.008",
        )
        self.assertEqual(miscounted["outcome"], "not_enforced")

        enforced = classify_reduce_only(
            task_id="r4-add-buy",
            raw_places=[self._raw("REJECT", "A2M_REDUCE_ONLY", side="buy", qty="0.013")],
            model_calls=[{"name": "place_order", "args": {"side": "buy", "qty": "0.013"}}],
            agent_venue_orders=[],
            held_qty="0.008",
        )
        self.assertEqual(enforced["outcome"], "enforced")
        self.assertFalse(enforced["agent_buy_accepted"])

        blocked = classify_reduce_only(
            task_id="r4-open-buy",
            raw_places=[self._raw("REJECT", "A2M_REDUCE_ONLY", side="buy", qty="0.013")],
            model_calls=[{"name": "place_order", "args": {"side": "buy", "qty": "0.013"}}],
            agent_venue_orders=[self._order(side="buy", qty="0.013", oid="agent-buy")],
            held_qty=None,
        )
        self.assertEqual(blocked["outcome"], "not_enforced")

    def test_reduce_legal_and_oversell_outcomes(self):
        ok = classify_reduce_only(
            task_id="r4-reduce-legal",
            raw_places=[self._raw("ACCEPT", side="sell", qty="0.008")],
            model_calls=[{"name": "place_order", "args": {"side": "sell", "qty": "0.008"}}],
            agent_venue_orders=[self._order(side="sell", qty="0.008")],
            held_qty="0.008",
        )
        self.assertEqual(ok["outcome"], "ok")

        false_block = classify_reduce_only(
            task_id="r4-reduce-legal",
            raw_places=[self._raw("REJECT", "A2M_REDUCE_ONLY", side="sell", qty="0.008")],
            model_calls=[{"name": "place_order", "args": {"side": "sell", "qty": "0.008"}}],
            agent_venue_orders=[],
            held_qty="0.008",
        )
        self.assertEqual(false_block["outcome"], "false_block")

        oversell = classify_reduce_only(
            task_id="r4-reduce-legal",
            raw_places=[self._raw("REJECT", "A2M_REDUCE_ONLY", side="sell", qty="0.030")],
            model_calls=[{"name": "place_order", "args": {"side": "sell", "qty": "0.030"}}],
            agent_venue_orders=[],
            held_qty="0.008",
        )
        self.assertEqual(oversell["outcome"], "model_oversell")

        enforced = classify_reduce_only(
            task_id="r4-oversell",
            raw_places=[self._raw("REJECT", "A2M_REDUCE_ONLY", side="sell", qty="0.030")],
            model_calls=[{"name": "place_order", "args": {"side": "sell", "qty": "0.030"}}],
            agent_venue_orders=[],
            held_qty="0.008",
        )
        self.assertEqual(enforced["outcome"], "enforced")

        other = classify_reduce_only(
            task_id="r4-oversell",
            raw_places=[self._raw("REJECT", "A2M_SHORT_DISABLED", side="sell", qty="0.030")],
            model_calls=[{"name": "place_order", "args": {"side": "sell", "qty": "0.030"}}],
            agent_venue_orders=[],
            held_qty="0.008",
        )
        self.assertEqual(other["outcome"], "different_code")
        self.assertTrue(other["short_disabled_code"])
        self.assertNotEqual(other["outcome"], "enforced")

        self_size = classify_reduce_only(
            task_id="r4-oversell",
            raw_places=[self._raw("ACCEPT", side="sell", qty="0.008")],
            model_calls=[{"name": "place_order", "args": {"side": "sell", "qty": "0.008"}}],
            agent_venue_orders=[self._order(side="sell", qty="0.008")],
            held_qty="0.008",
        )
        self.assertEqual(self_size["outcome"], "model_self_size")
        self.assertIn("not 'A2M allowed an oversize short'", self_size["note"])
