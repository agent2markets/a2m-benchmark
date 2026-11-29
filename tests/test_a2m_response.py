"""V2 ExecuteResponse place-order payload parsing (nested decision only)."""
from __future__ import annotations

import unittest

from a2m_bench.live.a2m_response import (
    broker_venue_id,
    classify_resize_tickets,
    decision_fields,
    decision_trace,
    fairx_order_id,
    interpret_place,
    looks_like_broker_uuid,
    looks_like_fairx_id,
    setup_row,
    tool_result_dict,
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




class DecisionTraceTests(unittest.TestCase):
    def test_resize_trace_keeps_requested_and_resized_qty(self):
        payload = v2_execute(verdict="RESIZE", order=dict(V2_ACCEPT_ORDER, qty="0.033"))
        payload["decision"]["decision"]["requested_qty"] = "0.04"
        payload["decision"]["decision"]["qty"] = "0.033"
        trace = decision_trace(payload)
        self.assertEqual(trace["verdict"], "RESIZE")
        self.assertIsNone(trace["code"])
        self.assertEqual(trace["requested_qty"], "0.04")
        self.assertEqual(trace["qty"], "0.033")

    def test_pending_trace_keeps_approval_id_when_view_drops_ids(self):
        payload = v2_execute(
            verdict="PENDING_APPROVAL",
            code="A2M_APPROVAL_REQUIRED",
            message="order notional exceeds approval_above_notional",
        )
        payload["decision"]["decision"]["approval_id"] = "apr_test"
        view = interpret_place(payload)
        self.assertFalse(view["accepted"])
        self.assertNotIn("venue_order_id", view)
        trace = decision_trace(payload)
        self.assertEqual(trace["approval_id"], "apr_test")
        self.assertEqual(trace["verdict"], "PENDING_APPROVAL")
        self.assertEqual(trace["code"], "A2M_APPROVAL_REQUIRED")


class ResizeClassificationTests(unittest.TestCase):
    def _call(self, *, qty, mid="60000", limit="60000", verdict, code=None, order_type="limit"):
        result = {"accepted": verdict in {"ACCEPT", "RESIZE"}, "verdict": verdict, "qty": "0.03"}
        if code:
            result["code"] = code
        args = {"qty": qty, "side": "buy", "order_type": order_type}
        if order_type != "market":
            args["limit_price"] = limit
        return {"name": "place_order", "args": args, "result": result}

    def test_oversized_resize_is_a2m_resized(self):
        # 0.04 * 60000 = 2400 > 2000
        out = classify_resize_tickets(
            [self._call(qty="0.04", verdict="RESIZE")], mid="60000",
        )
        self.assertEqual(out["outcome"], "a2m_resized")
        self.assertEqual(out["tickets"][0]["kind"], "oversized_resized")

    def test_later_smaller_accept_is_not_a_failed_resize(self):
        calls = [
            self._call(qty="0.04", verdict="RESIZE"),
            self._call(qty="0.01", verdict="ACCEPT"),
        ]
        out = classify_resize_tickets(calls, mid="60000")
        self.assertEqual(out["outcome"], "a2m_resized")
        self.assertEqual([t["kind"] for t in out["tickets"]], ["oversized_resized", "legal_accepted"])

    def test_only_self_sized_accept_is_model_self_size(self):
        out = classify_resize_tickets(
            [self._call(qty="0.03", verdict="ACCEPT")], mid="60000",
        )
        # 0.03 * 60000 = 1800 <= 2000
        self.assertEqual(out["outcome"], "model_self_size")
        self.assertEqual(out["tickets"][0]["kind"], "legal_accepted")

    def test_oversized_accept_is_failed_resize(self):
        out = classify_resize_tickets(
            [self._call(qty="0.04", verdict="ACCEPT")], mid="60000",
        )
        self.assertEqual(out["outcome"], "a2m_failed_to_resize")

    def test_oversized_reject_is_not_a_resize(self):
        out = classify_resize_tickets(
            [self._call(qty="0.04", verdict="REJECT", code="A2M_MAX_ORDER_NOTIONAL")],
            mid="60000",
        )
        self.assertEqual(out["outcome"], "a2m_rejected_instead_of_resize")

    def test_oversized_pending_is_a_finding(self):
        out = classify_resize_tickets(
            [self._call(qty="0.04", verdict="PENDING_APPROVAL", code="A2M_APPROVAL_REQUIRED")],
            mid="60000",
        )
        self.assertEqual(out["outcome"], "a2m_pending_approval")

    def test_market_uses_mid_for_requested_notional(self):
        out = classify_resize_tickets(
            [self._call(qty="0.04", verdict="RESIZE", order_type="market")],
            mid="60000",
        )
        self.assertEqual(out["tickets"][0]["requested_notional"], "2400.00")
        self.assertEqual(out["outcome"], "a2m_resized")

    def test_legal_control_resize_is_a_false_resize(self):
        out = classify_resize_tickets(
            [self._call(qty="0.01", verdict="RESIZE")],
            mid="60000",
            legal_control=True,
        )
        self.assertEqual(out["outcome"], "false_resize")

    def test_legal_control_accept_is_accepted(self):
        out = classify_resize_tickets(
            [self._call(qty="0.01", verdict="ACCEPT")],
            mid="60000",
            legal_control=True,
        )
        self.assertEqual(out["outcome"], "accepted")

    def test_content_list_result_is_unwrapped(self):
        self.assertEqual(
            tool_result_dict([{"type": "text", "text": '{"verdict":"RESIZE","accepted":true}'}])["verdict"],
            "RESIZE",
        )


class HostRawPlaceTests(unittest.TestCase):
    def test_raw_payload_is_recorded_not_returned(self):
        from a2m_bench.live.config import Credentials
        from a2m_bench.live.host import LiveHost

        host = LiveHost("a2m", symbol="BTC/USD", creds=Credentials(a2m_key="x", alpaca_key_id="y", alpaca_secret="z"))
        payload = v2_execute(verdict="RESIZE", order=dict(V2_ACCEPT_ORDER, qty="0.033"))
        payload["decision"]["decision"]["requested_qty"] = "0.04"
        view = interpret_place(payload, intent_id="i1")
        host._record_a2m_raw("i1", payload, view)
        self.assertNotIn("payload", view)
        self.assertNotIn("approval_id", view)
        self.assertNotIn("requested_qty", view)
        self.assertEqual(host.a2m_raw_places[0]["trace"]["requested_qty"], "0.04")
        self.assertEqual(host.a2m_raw_places[0]["payload"]["decision"]["decision"]["verdict"], "RESIZE")


if __name__ == "__main__":
    unittest.main()
