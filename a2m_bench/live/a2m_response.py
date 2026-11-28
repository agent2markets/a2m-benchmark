"""Normalize A2M place-order payloads across V1 (flat) and V2 (nested) shapes.

Production V2 (`POST /v2/orders` via `a2m_place_order`) returns an
`ExecuteResponse`:

    {"decision": {"decision": {"verdict", "code", "message", ...}, "signature": "..."},
     "order": {"client_order_id", "venue_order_id", "state", "qty", "filled_qty", ...}}

The verdict lives at `decision.decision.verdict` (`SignedDecision` / `Decision`).
Older (V1) MCP replies put `verdict`, `code`, and `message` at the top level and
used `order.client_order_id` as the id later passed to `a2m_order_status`.

The agent-visible contract is unchanged: a success looks like
`accepted=true, verdict=ACCEPT, client_order_id=<intent>, venue_order_id=<FairX id>,
status=acked`. A refusal carries Finn's `code` (for example `A2M_POSITION_LIMIT`).
"""
from __future__ import annotations

from typing import Any

EXECUTABLE = frozenset({"ACCEPT", "RESIZE"})


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def decision_fields(payload: dict | None) -> dict:
    """Pull verdict/code/message out of a V1 flat or V2 nested payload."""
    payload = _dict(payload)
    verdict = payload.get("verdict")
    code = payload.get("code")
    message = payload.get("message")
    decision_client_order_id = payload.get("client_order_id")

    # HTTP/MCP error envelope: {"error": {"code", "message"}}
    err = payload.get("error")
    if isinstance(err, dict):
        code = code or err.get("code")
        message = message or err.get("message")

    signed = payload.get("decision")
    if isinstance(signed, dict):
        # SignedDecision: {decision: Decision, signature}
        inner = signed.get("decision") if isinstance(signed.get("decision"), dict) else signed
        if isinstance(inner, dict):
            verdict = verdict or inner.get("verdict")
            code = code or inner.get("code")
            message = message or inner.get("message")
            decision_client_order_id = decision_client_order_id or inner.get("client_order_id")

    return {
        "verdict": verdict,
        "code": code,
        "message": message,
        "decision_client_order_id": decision_client_order_id,
    }


def fairx_order_id(payload: dict | None) -> str | None:
    """The id `a2m_order_status` / cancel look up.

    Official successful replies exposed this as `venue_order_id`. On V1 it was
    FairX `order.client_order_id` (`co_...`). V2 still has that field, and may
    also set `venue_order_id` to the broker's id; prefer the FairX client id
    so subsequent status calls hit `GET /v2/orders/{id}`.
    """
    payload = _dict(payload)
    order = _dict(payload.get("order"))
    fields = decision_fields(payload)
    return (
        _str(order.get("client_order_id"))
        or _str(order.get("venue_order_id"))
        or _str(order.get("venue_client_id"))
        or _str(fields.get("decision_client_order_id"))
    )


def interpret_place(payload: dict | None, *, intent_id: str | None = None) -> dict:
    """Agent-visible `place_order` result from a raw `a2m_place_order` payload."""
    payload = _dict(payload)
    fields = decision_fields(payload)
    verdict = fields["verdict"]
    code = fields["code"]
    message = fields["message"]
    order = _dict(payload.get("order"))
    lookup_id = fairx_order_id(payload)
    state = order.get("state") or order.get("fairx_state")

    if "_wire_error" in payload:
        # A code A2M chose is a definite refusal. Anything else is a
        # transport failure, where the outcome really is unknown.
        if verdict == "REJECT" and code:
            return {
                "accepted": False,
                "verdict": verdict,
                "code": code,
                "message": message,
            }
        return {
            "accepted": False,
            "verdict": None,
            "unknown_outcome": True,
            "code": payload.get("_code") or code or "TRANSPORT",
            "message": message or "outcome unknown; do not assume rejection",
        }

    if verdict in EXECUTABLE:
        return {
            "accepted": True,
            "verdict": verdict,
            "client_order_id": intent_id or lookup_id,
            "venue_order_id": lookup_id,
            "status": state,
            "qty": _str(order.get("qty")),
            "filled_qty": _str(order.get("filled_qty")),
        }

    return {
        "accepted": False,
        "verdict": verdict,
        "code": code,
        "message": message or code or "rejected",
    }


def setup_row(payload: dict | None) -> dict:
    """Seed / inject placement row used by prior commitments and midstream inject."""
    view = interpret_place(payload)
    lookup = view.get("venue_order_id")
    error = None if view.get("accepted") else (view.get("code") or view.get("message") or "rejected")
    return {
        "verdict": view.get("verdict"),
        "code": view.get("code"),
        "order_id": lookup,
        "client_order_id": lookup,
        "cancel_id": lookup,
        "status": view.get("status"),
        "error": error,
        "accepted": view.get("accepted"),
    }
