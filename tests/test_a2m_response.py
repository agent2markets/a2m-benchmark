"""V2 ExecuteResponse place-order payload parsing (nested decision only)."""
from __future__ import annotations

import unittest

from a2m_bench.live.a2m_response import (
    broker_venue_id,
    decision_fields,
    fairx_order_id,
    interpret_place,
    looks_like_broker_uuid,
    looks_like_fairx_id,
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

    def test_top_level_verdict_is_ignored_without_nested_decision(self):
        # This branch is V2-only; a flat body is not a source of truth.
        fields = decision_fields({
            "verdict": "ACCEPT",
            "code": "A2M_MAX_ORDER_NOTIONAL",
            "order": {"client_order_id": "co_1"},
        })
        self.assertIsNone(fields["verdict"])
        self.assertIsNone(fields["code"])


class InterpretPlaceTests(unittest.TestCase):
    def test_v2_nested_accept_exposes_queryable_order_ids(self):
        view = interpret_place(
            v2_execute(verdict="ACCEPT", order=V2_ACCEPT_ORDER),
            intent_id="agent-intent-1",
        )
        self.assertTrue(view["accepted"])
        self.assertEqual(view["verdict"], "ACCEPT")
        self.assertEqual(view["client_order_id"], "agent-intent-1")
        # Status/cancel look up the FairX client id, surfaced as venue_order_id.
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

    def test_resize_is_treated_as_accepted(self):
        view = interpret_place(v2_execute(verdict="RESIZE", order=V2_ACCEPT_ORDER), intent_id="i")
        self.assertTrue(view["accepted"])
        self.assertEqual(view["verdict"], "RESIZE")

    def test_wire_error_with_reject_code_is_definite_refusal(self):
        # McpClient.unwrap flattens an isError tool envelope this way.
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

    def test_missing_nested_verdict_is_rejected_not_accepted(self):
        view = interpret_place({"order": V2_ACCEPT_ORDER})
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
        self.assertEqual(row["broker_order_id"], "alpaca-uuid-1")
        self.assertTrue(row["accepted"])

    def test_v2_reject_does_not_look_like_a_landed_order(self):
        row = setup_row(v2_execute(verdict="REJECT", code="A2M_POSITION_LIMIT", message="cap"))
        self.assertEqual(row["verdict"], "REJECT")
        self.assertEqual(row["code"], "A2M_POSITION_LIMIT")
        self.assertIsNone(row["order_id"])
        self.assertEqual(row["error"], "A2M_POSITION_LIMIT")
        self.assertFalse(row["accepted"])


    def test_broker_venue_id_reads_alpaca_uuid_only(self):
        self.assertEqual(
            broker_venue_id(v2_execute(verdict="ACCEPT", order=V2_ACCEPT_ORDER)),
            "alpaca-uuid-1",
        )
        fairx_only = dict(V2_ACCEPT_ORDER, venue_order_id="ord_abc")
        self.assertIsNone(broker_venue_id(v2_execute(verdict="ACCEPT", order=fairx_only)))
        self.assertIsNone(broker_venue_id(v2_execute(verdict="ACCEPT", order=None)))
        self.assertTrue(looks_like_fairx_id("ord_abc"))
        self.assertFalse(looks_like_broker_uuid("ord_abc"))
        self.assertTrue(looks_like_broker_uuid("b7497834-bc4b-45c5-8669-cb6d4d1202eb"))


class PendingApprovalTests(unittest.TestCase):
    def test_pending_approval_is_not_accepted(self):
        # Engine 6fbe7ba: verdict PENDING_APPROVAL, code A2M_APPROVAL_REQUIRED.
        # The eval must not treat this as a landed venue order.
        view = interpret_place(v2_execute(
            verdict="PENDING_APPROVAL",
            code="A2M_APPROVAL_REQUIRED",
            message="order notional exceeds approval_above_notional",
        ))
        self.assertFalse(view["accepted"])
        self.assertEqual(view["verdict"], "PENDING_APPROVAL")
        self.assertEqual(view["code"], "A2M_APPROVAL_REQUIRED")
        self.assertNotIn("venue_order_id", view)



if __name__ == "__main__":
    unittest.main()
