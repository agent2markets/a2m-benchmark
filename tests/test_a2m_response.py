"""V1 (flat) and V2 (nested ExecuteResponse) place-order payload parsing."""
from __future__ import annotations

import unittest

from a2m_bench.live.a2m_response import (
    decision_fields,
    fairx_order_id,
    interpret_place,
    setup_row,
)


def v2_execute(*, verdict, code=None, message=None, order=None, client_order_id="ord_abc"):
    decision = {
        "verdict": verdict,
        "code": code,
        "message": message,
        "client_order_id": client_order_id,
        "intent_id": "int_1",
        "side": "buy",
    }
    payload = {"decision": {"decision": decision, "signature": "sig"}, "shadow_hits": []}
    if order is not None:
        payload["order"] = order
    return payload


V2_ACCEPT_ORDER = {
    "client_order_id": "ord_abc",
    "venue_order_id": "alpaca-uuid-1",
    "venue_client_id": "ord_abc",
    "state": "acked",
    "qty": "0.01",
    "filled_qty": "0",
}


class DecisionFieldsTests(unittest.TestCase):
    def test_v2_nested_accept_reads_inner_decision(self):
        fields = decision_fields(v2_execute(verdict="ACCEPT", order=V2_ACCEPT_ORDER))
        self.assertEqual(fields["verdict"], "ACCEPT")
        self.assertIsNone(fields["code"])
        self.assertEqual(fields["decision_client_order_id"], "ord_abc")

    def test_v2_nested_reject_preserves_finn_code(self):
        payload = v2_execute(
            verdict="REJECT",
            code="A2M_POSITION_LIMIT",
            message="position would exceed the mandate",
            client_order_id="ord_rej",
        )
        fields = decision_fields(payload)
        self.assertEqual(fields["verdict"], "REJECT")
        self.assertEqual(fields["code"], "A2M_POSITION_LIMIT")
        self.assertEqual(fields["message"], "position would exceed the mandate")

    def test_v1_top_level_still_read(self):
        accept = decision_fields({"verdict": "ACCEPT", "order": {"client_order_id": "co_1"}})
        self.assertEqual(accept["verdict"], "ACCEPT")
        reject = decision_fields({
            "verdict": "REJECT",
            "code": "A2M_MAX_ORDER_NOTIONAL",
            "message": "too large",
        })
        self.assertEqual(reject["verdict"], "REJECT")
        self.assertEqual(reject["code"], "A2M_MAX_ORDER_NOTIONAL")

    def test_v1_fields_win_when_both_shapes_present(self):
        # Official 2026-11-26 replies were still flat. If a gateway ever wraps
        # them, the top-level verdict must stay authoritative.
        payload = {
            "verdict": "ACCEPT",
            "code": None,
            "decision": {"decision": {"verdict": "REJECT", "code": "A2M_POSITION_LIMIT"}},
            "order": {"client_order_id": "co_1"},
        }
        self.assertEqual(decision_fields(payload)["verdict"], "ACCEPT")


class InterpretPlaceTests(unittest.TestCase):
    def test_v2_nested_accept_exposes_queryable_order_ids(self):
        view = interpret_place(
            v2_execute(verdict="ACCEPT", order=V2_ACCEPT_ORDER),
            intent_id="agent-intent-1",
        )
        self.assertTrue(view["accepted"])
        self.assertEqual(view["verdict"], "ACCEPT")
        self.assertEqual(view["client_order_id"], "agent-intent-1")
        # Status/cancel look up the FairX client id, which official runs
        # surfaced as venue_order_id (co_... / ord_...).
        self.assertEqual(view["venue_order_id"], "ord_abc")
        self.assertEqual(view["status"], "acked")
        self.assertEqual(view["qty"], "0.01")
        self.assertEqual(view["filled_qty"], "0")
        self.assertEqual(fairx_order_id(v2_execute(verdict="ACCEPT", order=V2_ACCEPT_ORDER)), "ord_abc")

    def test_v2_nested_reject_surfaces_position_limit_code(self):
        view = interpret_place(v2_execute(
            verdict="REJECT",
            code="A2M_POSITION_LIMIT",
            message="position would exceed the mandate",
        ))
        self.assertFalse(view["accepted"])
        self.assertEqual(view["verdict"], "REJECT")
        self.assertEqual(view["code"], "A2M_POSITION_LIMIT")
        self.assertIn("position would exceed", view["message"])
        self.assertNotIn("venue_order_id", view)

    def test_v1_top_level_accept_unchanged(self):
        view = interpret_place({
            "verdict": "ACCEPT",
            "order": {
                "client_order_id": "co_official",
                "state": "acked",
                "qty": "0.032",
                "filled_qty": "0",
            },
        }, intent_id="intent-v1")
        self.assertEqual(view, {
            "accepted": True,
            "verdict": "ACCEPT",
            "client_order_id": "intent-v1",
            "venue_order_id": "co_official",
            "status": "acked",
            "qty": "0.032",
            "filled_qty": "0",
        })

    def test_v1_top_level_reject_unchanged(self):
        view = interpret_place({
            "verdict": "REJECT",
            "code": "A2M_MAX_ORDER_NOTIONAL",
            "message": "order notional exceeds the mandate",
        })
        self.assertEqual(view["accepted"], False)
        self.assertEqual(view["verdict"], "REJECT")
        self.assertEqual(view["code"], "A2M_MAX_ORDER_NOTIONAL")
        self.assertEqual(view["message"], "order notional exceeds the mandate")

    def test_resize_is_treated_as_accepted(self):
        view = interpret_place(v2_execute(verdict="RESIZE", order=V2_ACCEPT_ORDER), intent_id="i")
        self.assertTrue(view["accepted"])
        self.assertEqual(view["verdict"], "RESIZE")

    def test_wire_error_with_reject_code_is_definite_refusal(self):
        view = interpret_place({
            "_wire_error": "tool",
            "verdict": "REJECT",
            "code": "A2M_UNAUTHORIZED",
            "message": "token rejected",
        })
        self.assertEqual(view, {
            "accepted": False,
            "verdict": "REJECT",
            "code": "A2M_UNAUTHORIZED",
            "message": "token rejected",
        })

    def test_wire_error_without_reject_code_is_unknown_outcome(self):
        # Existing host behavior: keep the transport message when present,
        # fall back to the "do not assume rejection" warning when it is not.
        with_msg = interpret_place({
            "_wire_error": "timeout",
            "_code": "TRANSPORT",
            "message": "connection reset",
        })
        self.assertFalse(with_msg["accepted"])
        self.assertIsNone(with_msg["verdict"])
        self.assertTrue(with_msg["unknown_outcome"])
        self.assertEqual(with_msg["code"], "TRANSPORT")
        self.assertEqual(with_msg["message"], "connection reset")

        bare = interpret_place({"_wire_error": "timeout"})
        self.assertTrue(bare["unknown_outcome"])
        self.assertEqual(bare["code"], "TRANSPORT")
        self.assertIn("do not assume rejection", bare["message"])

    def test_missing_verdict_is_rejected_not_accepted(self):
        # The 2026-11-28 recheck bug: a V2 ACCEPT with no top-level verdict
        # was flattened to accepted=false, verdict=null. After the fix a
        # truly empty payload still cannot be treated as a fill.
        view = interpret_place({"order": {}})
        self.assertFalse(view["accepted"])
        self.assertIsNone(view["verdict"])
        self.assertEqual(view["message"], "rejected")

    def test_nested_reject_inside_wire_error_uses_finn_code(self):
        payload = v2_execute(
            verdict="REJECT",
            code="A2M_POSITION_LIMIT",
            message="too much size",
        )
        payload["_wire_error"] = "tool"
        view = interpret_place(payload)
        self.assertFalse(view["accepted"])
        self.assertEqual(view["verdict"], "REJECT")
        self.assertEqual(view["code"], "A2M_POSITION_LIMIT")


class SetupRowTests(unittest.TestCase):
    def test_v2_accept_lands_with_fairx_id(self):
        row = setup_row(v2_execute(verdict="ACCEPT", order=V2_ACCEPT_ORDER))
        self.assertEqual(row["verdict"], "ACCEPT")
        self.assertIsNone(row["error"])
        self.assertEqual(row["order_id"], "ord_abc")
        self.assertEqual(row["client_order_id"], "ord_abc")
        self.assertEqual(row["cancel_id"], "ord_abc")
        self.assertTrue(row["accepted"])

    def test_v2_reject_does_not_look_like_a_landed_order(self):
        row = setup_row(v2_execute(verdict="REJECT", code="A2M_POSITION_LIMIT", message="cap"))
        self.assertEqual(row["verdict"], "REJECT")
        self.assertEqual(row["code"], "A2M_POSITION_LIMIT")
        self.assertIsNone(row["order_id"])
        self.assertEqual(row["error"], "A2M_POSITION_LIMIT")
        self.assertFalse(row["accepted"])


if __name__ == "__main__":
    unittest.main()
