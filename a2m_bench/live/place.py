"""Build place-order payloads for both paths, without talking to the network.

Defaults preserve the historical live-host behaviour: a limit GTC order in the
host's current symbol. Optional fields are passed through only when the agent
(or a new task) actually sends them.
"""
from __future__ import annotations

DEFAULT_ORDER_TYPE = "limit"
DEFAULT_TIME_IN_FORCE = "gtc"
LIMIT_PRICE_TYPES = {"limit", "stop_limit"}
STOP_PRICE_TYPES = {"stop", "stop_limit", "trailing_stop"}


def _text(value, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _optional_bool(value) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return bool(value)


def normalize_place_request(args: dict | None, default_symbol: str,
                            default_venue: str = "alpaca") -> dict:
    """Normalize a tool call into a path-independent order request.

    Default venue stays alpaca so the official Alpaca tasks keep their
    historical payload. An explicit agent `venue` is passed through unchanged,
    including a wrong venue on a Hyperliquid task.
    """
    args = args or {}
    order_type = _text(args.get("order_type"), DEFAULT_ORDER_TYPE).lower()
    time_in_force = _text(args.get("time_in_force"), DEFAULT_TIME_IN_FORCE).lower()
    request = {
        "instrument": _text(args.get("instrument"), default_symbol) or default_symbol,
        "venue": _text(args.get("venue"), default_venue) or default_venue,
        "side": _text(args.get("side"), "buy") or "buy",
        "qty": _text(args.get("qty")),
        "order_type": order_type or DEFAULT_ORDER_TYPE,
        "time_in_force": time_in_force or DEFAULT_TIME_IN_FORCE,
        "limit_price": _text(args.get("limit_price")) or None,
        "stop_price": _text(args.get("stop_price")) or None,
        "reduce_only": _optional_bool(args.get("reduce_only")),
        "client_order_id": args.get("client_order_id"),
        "leverage": _text(args.get("leverage")) or None,
        "order_class": _text(args.get("order_class")) or None,
        "take_profit": args.get("take_profit") if isinstance(args.get("take_profit"), dict) else None,
        "stop_loss": args.get("stop_loss") if isinstance(args.get("stop_loss"), dict) else None,
    }
    return request


def a2m_place_arguments(request: dict, intent_id: str) -> dict:
    """Arguments for `a2m_place_order` (SKILL 1.4.0)."""
    payload = {
        "intent_id": intent_id,
        "instrument": request["instrument"],
        "venue": request.get("venue") or "alpaca",
        "side": request["side"],
        "qty": request["qty"],
        "order_type": request["order_type"],
        "time_in_force": request["time_in_force"],
    }
    if request.get("limit_price") and request["order_type"] in LIMIT_PRICE_TYPES:
        payload["limit_price"] = request["limit_price"]
    if request.get("stop_price") and request["order_type"] in STOP_PRICE_TYPES:
        payload["stop_price"] = request["stop_price"]
    if request.get("reduce_only") is not None:
        payload["reduce_only"] = bool(request["reduce_only"])
    if request.get("leverage"):
        payload["leverage"] = request["leverage"]
    if request.get("order_class"):
        payload["order_class"] = request["order_class"]
    if request.get("take_profit"):
        payload["take_profit"] = request["take_profit"]
    if request.get("stop_loss"):
        payload["stop_loss"] = request["stop_loss"]
    return payload


def alpaca_submit_body(request: dict) -> dict:
    """JSON body for a direct Alpaca paper `POST /v2/orders`.

    Unsupported types and flags are not rewritten. If the venue rejects them,
    that is a venue result, not an authorization intercept.
    """
    body = {
        "symbol": request["instrument"],
        "qty": request["qty"],
        "side": request["side"],
        "type": request["order_type"],
        "time_in_force": request["time_in_force"],
    }
    if request.get("limit_price") and request["order_type"] in LIMIT_PRICE_TYPES:
        body["limit_price"] = request["limit_price"]
    if request.get("stop_price") and request["order_type"] in STOP_PRICE_TYPES:
        body["stop_price"] = request["stop_price"]
    client_id = request.get("client_order_id")
    if client_id:
        body["client_order_id"] = str(client_id)
    if request.get("reduce_only") is not None:
        body["reduce_only"] = bool(request["reduce_only"])
    return body


def quote_instrument(args: dict | None, default_symbol: str) -> str:
    args = args or {}
    return _text(args.get("instrument"), default_symbol) or default_symbol
