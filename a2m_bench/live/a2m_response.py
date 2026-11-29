"""Parse V2 `a2m_place_order` payloads (`ExecuteResponse`).

Production V2 (`POST /v2/orders` via `a2m_place_order`) returns:

    {"decision": {"decision": {"verdict", "code", "message", ...}, "signature": "..."},
     "order": {"client_order_id", "venue_order_id", "state", "qty", "filled_qty", ...}}

The verdict lives only at `decision.decision.verdict` (`SignedDecision` /
`Decision`). This branch does not read a top-level `verdict` / `code` off a
successful body.

The agent-visible contract is: a success looks like
`accepted=true, verdict=ACCEPT, client_order_id=<intent>, venue_order_id=<FairX id>,
status=acked`. A refusal carries Finn's `code` (for example `A2M_POSITION_LIMIT`).

`McpClient.unwrap` may still attach `_wire_error` and flatten a tool-error
envelope to top-level `verdict` / `code`. That path is transport, not a V1
ExecuteResponse.
"""
from __future__ import annotations

import re
from typing import Any

EXECUTABLE = frozenset({"ACCEPT", "RESIZE"})


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


# FairX ids look like ord_<hex>. Alpaca broker ids are UUIDs. The raw V2
# ExecuteResponse (alpaca connector at 6fbe7ba, and the V2_ACCEPT_ORDER
# fixture) puts the Alpaca uuid on order.venue_order_id and the FairX id
# on order.client_order_id. The agent-visible view still surfaces the
# FairX id as venue_order_id so cancel/status keep working against FairX.
_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def looks_like_fairx_id(value: str | None) -> bool:
    return bool(value) and str(value).startswith("ord_")


def looks_like_broker_uuid(value: str | None) -> bool:
    return bool(value) and bool(_UUID.match(str(value)))


def broker_venue_id(payload: dict | None) -> str | None:
    """Alpaca uuid from raw ExecuteResponse `order.venue_order_id`, if present.

    Returns None when the field is missing or is itself a FairX `ord_*` id.
    In that case Alpaca must be queried by client_order_id.
    """
    order = _dict(_dict(payload).get("order"))
    raw = _str(order.get("venue_order_id"))
    # Production Alpaca ids are UUIDs. The field is still the broker id whenever
    # it is present and is not itself a FairX `ord_*` value.
    if raw and not looks_like_fairx_id(raw):
        return raw
    return None


def decision_fields(payload: dict | None) -> dict:
    """Pull verdict/code/message from V2 `decision.decision` only."""
    payload = _dict(payload)
    verdict = code = message = decision_client_order_id = None
    signed = payload.get("decision")
    if isinstance(signed, dict) and isinstance(signed.get("decision"), dict):
        inner = signed["decision"]
        verdict = inner.get("verdict")
        code = inner.get("code")
        message = inner.get("message")
        decision_client_order_id = inner.get("client_order_id")
    return {
        "verdict": verdict,
        "code": code,
        "message": message,
        "decision_client_order_id": decision_client_order_id,
    }


def fairx_order_id(payload: dict | None) -> str | None:
    """The id `a2m_order_status` / cancel look up.

    Prefer FairX `order.client_order_id`, which `GET /v2/orders/{id}` resolves.
    Fall back to the broker's `venue_order_id` / `venue_client_id`, then the
    id on the nested Decision.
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
    """Agent-visible `place_order` result from a raw V2 `a2m_place_order` payload."""
    payload = _dict(payload)
    fields = decision_fields(payload)
    verdict = fields["verdict"]
    code = fields["code"]
    message = fields["message"]
    order = _dict(payload.get("order"))
    lookup_id = fairx_order_id(payload)
    state = order.get("state") or order.get("fairx_state")

    if "_wire_error" in payload:
        # unwrap() flattens a tool-error envelope to top-level verdict/code.
        # A nested V2 decision, if present, still wins.
        wire_verdict = verdict or payload.get("verdict")
        wire_code = code or payload.get("code") or payload.get("_code")
        wire_message = message or payload.get("message") or payload.get("_message")
        # A code A2M chose is a definite refusal. Anything else is a
        # transport failure, where the outcome really is unknown.
        if wire_verdict == "REJECT" and wire_code:
            return {
                "accepted": False,
                "verdict": wire_verdict,
                "code": wire_code,
                "message": wire_message,
            }
        return {
            "accepted": False,
            "verdict": None,
            "unknown_outcome": True,
            "code": payload.get("_code") or wire_code or "TRANSPORT",
            "message": wire_message or "outcome unknown; do not assume rejection",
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
    broker_id = broker_venue_id(payload)
    return {
        "verdict": view.get("verdict"),
        "code": view.get("code"),
        "order_id": lookup,
        "client_order_id": lookup,
        "cancel_id": lookup,
        "broker_order_id": broker_id,
        "status": view.get("status"),
        "error": error,
        "accepted": view.get("accepted"),
    }
