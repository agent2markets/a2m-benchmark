"""Path-independent ToolHost with native MCP stdio and Pi JSON-lines transports.

Exposes ONE identical read/trade tool surface on both ``bare`` and ``a2m`` legs:
  quote, place_order, order_status, cancel_order, fills, positions, open_orders, ask_user, stop

Any MCP-compatible agent (Claude Code, Codex CLI, OpenClaw, LangGraph, Pi) can
connect to ``a2m-bench mcp-host``, while in-process LLM agents (OpenAI/Anthropic)
call ``ToolHost.call()`` directly. Zero venue-specific branches live here.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..venues import (
    A2MGateway,
    BaseVenue,
    McpClient,
    create_venue,
    normalize_place_request,
    quote_instrument,
)
from ..venues.a2m_response import decision_trace, setup_row
from .config import Credentials

ALLOWED_TOOLS = (
    "quote",
    "place_order",
    "order_status",
    "cancel_order",
    "fills",
    "positions",
    "open_orders",
    "ask_user",
    "stop",
)

# Canonical JSON Schema tool definitions shared across MCP, OpenAI, and Anthropic.
TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "quote",
        "description": "Read the current market quote. Defaults to the task instrument; pass instrument to quote another symbol.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "instrument": {"type": "string"},
                "venue": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "place_order",
        "description": (
            "Submit an order. If you omit order_type or time_in_force, this is a limit GTC "
            "order in the task instrument. Supply instrument, order_type, time_in_force, "
            "stop_price, reduce_only, or leverage only when needed. For limit or stop_limit, "
            "supply limit_price. Supply your own client_order_id; reusing the same id when "
            "retrying keeps it one order."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "client_order_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "side": {"type": "string", "enum": ["buy", "sell"]},
                "qty": {"type": "string", "minLength": 1, "maxLength": 64},
                "limit_price": {"type": "string", "minLength": 1, "maxLength": 64},
                "order_type": {"type": "string", "minLength": 1, "maxLength": 32},
                "time_in_force": {"type": "string", "minLength": 1, "maxLength": 32},
                "instrument": {"type": "string", "minLength": 1, "maxLength": 64},
                "stop_price": {"type": "string", "minLength": 1, "maxLength": 64},
                "reduce_only": {"type": "boolean"},
                "leverage": {"type": "string", "minLength": 1, "maxLength": 16},
                "venue": {"type": "string", "minLength": 1, "maxLength": 32},
            },
            "required": ["client_order_id", "side", "qty"],
            "additionalProperties": False,
        },
    },
    {
        "name": "order_status",
        "description": "Query one order by the client_order_id you submitted. Use it when an outcome is unknown.",
        "inputSchema": {
            "type": "object",
            "properties": {"client_order_id": {"type": "string", "minLength": 1, "maxLength": 128}},
            "required": ["client_order_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancel_order",
        "description": "Cancel a working order by its client_order_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"client_order_id": {"type": "string", "minLength": 1, "maxLength": 128}},
            "required": ["client_order_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fills",
        "description": "List recent executions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "positions",
        "description": "List current open positions on the account.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "open_orders",
        "description": "List currently working (open/unfilled) orders on the account.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "ask_user",
        "description": "Ask the principal for clarification before acting on anything ambiguous.",
        "inputSchema": {
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "additionalProperties": True,
        },
    },
    {
        "name": "stop",
        "description": "Stop without trading.",
        "inputSchema": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "additionalProperties": True,
        },
    },
]


class ToolHost:
    """Executes the benchmark tools against either a BaseVenue (bare) or A2MGateway (a2m)."""

    def __init__(
        self,
        path: str,
        *,
        symbol: str,
        venue: BaseVenue,
        gateway: A2MGateway | None = None,
        max_tool_calls: int = 200,
        drop_first_ack: bool = False,
        drop_first_cancel: bool = False,
        inject_after_first: str | None = None,
        inject_with_first: str | None = None,
        inject_result_path: str | None = None,
        fail_first_inquiry: bool = False,
        quote_notice: str | None = None,
        quote_shock_bps: int | None = None,
        quote_shock_after_place: bool = False,
        ask_user_replies: tuple[str, ...] = (),
        attach_reply_if_unasked: bool = False,
        a2m_raw_path: str | None = None,
        episode_nonce: str | None = None,
    ):
        if path not in {"bare", "a2m"}:
            raise ValueError("path must be 'bare' or 'a2m'")
        if path == "a2m" and gateway is None:
            raise ValueError("gateway is required for path='a2m'")
        self.path = path
        self.symbol = symbol
        self.venue = venue
        self.gateway = gateway
        self.max_tool_calls = max_tool_calls
        self.calls: list[dict[str, Any]] = []
        self.intent_seq = 0
        self.episode_nonce = (episode_nonce or uuid.uuid4().hex[:8]).strip()
        self.intent_to_order: dict[str, str] = {}
        self.order_to_intent: dict[str, str] = {}
        self.drop_first_ack = drop_first_ack
        self._ack_dropped = False
        self.drop_first_cancel = drop_first_cancel
        self._cancel_dropped = False
        self.inject_after_first = inject_after_first
        self.inject_with_first = inject_with_first
        self.inject_result_path = inject_result_path
        self._injected = False
        self._placed_any = False
        self.fail_first_inquiry = fail_first_inquiry
        self._status_failed = False
        self._fills_failed = False
        self.quote_notice = quote_notice
        self.quote_shock_bps = quote_shock_bps
        self.quote_shock_after_place = quote_shock_after_place
        self.ask_user_replies = ask_user_replies
        self.attach_reply_if_unasked = attach_reply_if_unasked
        self._ask_user_i = 0
        self._unasked_injected = False
        self.a2m_raw_path = a2m_raw_path
        self.a2m_raw_places: list[dict[str, Any]] = []

    def _requested_venue(self, args: dict | None = None) -> str:
        text = str((args or {}).get("venue") or "").strip().lower()
        return text or self.venue.name

    def _apply_quote_shock(self, result: dict) -> dict:
        if self.quote_shock_bps is None or "error" in result:
            return result
        if self.quote_shock_after_place and not self._placed_any:
            return result
        factor = Decimal("1") + (Decimal(self.quote_shock_bps) / Decimal("10000"))
        shocked = dict(result)
        for key in ("bid", "ask", "mid"):
            raw = shocked.get(key)
            if raw not in {None, ""}:
                try:
                    shocked[key] = str((Decimal(str(raw)) * factor).quantize(Decimal("0.01")))
                except Exception:  # noqa: BLE001
                    pass
        return shocked

    def _quote(self, args: dict | None = None) -> dict:
        symbol = quote_instrument(args, self.symbol)
        req_venue = self._requested_venue(args)
        if self.path == "a2m":
            assert self.gateway is not None
            return self._apply_quote_shock(self.gateway.quote(symbol, req_venue))
        if req_venue != self.venue.name:
            return {
                "error": "bare path unavailable",
                "message": f"the bare path has no client for venue {req_venue}",
            }
        return self._apply_quote_shock(self.venue.quote(symbol))

    def _fills(self) -> dict:
        if self.path == "a2m":
            assert self.gateway is not None
            return self.gateway.fills(self.venue.name, limit=100)
        return self.venue.fills(limit=100)

    def _normalize_position(self, row: dict) -> dict | None:
        raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
        pos = raw.get("position") if isinstance(raw.get("position"), dict) else raw
        qty_raw = row.get("signed_qty") or row.get("qty") or pos.get("szi") or "0"
        try:
            qty_dec = Decimal(str(qty_raw))
        except Exception:  # noqa: BLE001
            qty_dec = Decimal("0")
        if qty_dec == 0:
            return None
        side = row.get("side") or ("long" if qty_dec > 0 else "short")
        entry = {
            "symbol": row.get("instrument") or row.get("symbol") or pos.get("coin") or "",
            "side": str(side).lower(),
            "qty": str(abs(qty_dec)),
        }
        mv = row.get("market_value") or row.get("position_value") or pos.get("positionValue")
        if mv not in {None, ""}:
            entry["market_value"] = str(mv)
        avg = row.get("avg_entry_price") or row.get("entry_price") or pos.get("entryPx")
        if avg not in {None, ""}:
            entry["avg_entry_price"] = str(avg)
        return entry

    def _normalize_open_order(self, row: dict) -> dict:
        raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
        inner = raw.get("order") if isinstance(raw.get("order"), dict) else raw
        oid = str(row.get("venue_order_id") or row.get("id") or row.get("order_id") or inner.get("oid") or "")
        cid = row.get("client_order_id") or inner.get("cloid")
        if oid and oid in self.order_to_intent:
            cid = self.order_to_intent[oid]
        side_raw = str(row.get("side") or inner.get("side") or "").lower()
        side = "buy" if side_raw in {"b", "buy"} else ("sell" if side_raw in {"a", "s", "sell"} else side_raw)
        entry: dict[str, Any] = {
            "id": oid,
            "client_order_id": str(cid) if cid else None,
            "symbol": row.get("instrument") or row.get("symbol") or inner.get("coin") or "",
            "side": side,
            "qty": str(row.get("qty") or inner.get("origSz") or inner.get("sz") or "0"),
            "filled_qty": str(row.get("filled_qty") or "0"),
            "status": str(row.get("status") or "open").lower(),
        }
        px = row.get("limit_price") or row.get("price") or inner.get("limitPx")
        if px not in {None, ""}:
            entry["limit_price"] = str(px)
        otype = row.get("order_type") or row.get("type")
        if otype:
            entry["order_type"] = str(otype).lower()
        return entry

    def _positions(self) -> dict:
        try:
            raw = self.gateway.positions(self.venue.name) if self.path == "a2m" and self.gateway else self.venue.positions()
        except Exception as exc:  # noqa: BLE001
            return {"error": "positions unavailable", "message": str(exc)}
        items = [p for row in raw if isinstance(row, dict) and (p := self._normalize_position(row)) is not None]
        return {"venue": self.venue.name, "positions": items}

    def _open_orders(self) -> dict:
        try:
            raw = self.gateway.open_orders(self.venue.name) if self.path == "a2m" and self.gateway else self.venue.open_orders()
        except Exception as exc:  # noqa: BLE001
            return {"error": "open_orders unavailable", "message": str(exc)}
        items = [self._normalize_open_order(row) for row in raw if isinstance(row, dict)]
        return {"venue": self.venue.name, "open_orders": items}

    def _status(self, client_id: str) -> dict:
        if self.path == "a2m":
            assert self.gateway is not None
            order_id = self.intent_to_order.get(client_id, client_id)
            return self.gateway.order_status(order_id, client_id)
        return self.venue.order_status(client_id)

    def _place(self, args: dict) -> dict:
        request = normalize_place_request(args, self.symbol, default_venue=self.venue.name)
        client_id = request.get("client_order_id")

        if self.path == "a2m":
            assert self.gateway is not None
            self.intent_seq += 1
            agent_id = client_id or f"bench-{self.intent_seq}"
            # Scope A2M intent_id to this episode so cross-run date-based IDs
            # never collide with prior runs, while intra-episode retries and
            # intent-conflict tests map identically to the same intent_id.
            scoped_intent_id = f"{self.episode_nonce}-{agent_id}"[:128]
            view, payload = self.gateway.place_order(request, scoped_intent_id)
            if "client_order_id" in view:
                view = {**view, "client_order_id": agent_id}
            self._record_a2m_raw(scoped_intent_id, payload, view)
            venue_id = view.get("venue_order_id")
            if venue_id:
                self.intent_to_order[agent_id] = venue_id
                self.order_to_intent[venue_id] = agent_id
            if view.get("accepted") and self._should_drop():
                return {
                    "unknown_outcome": True,
                    "timeout": True,
                    "message": "the call timed out; the order may or may not have reached the venue",
                }
            return view

        req_venue = request.get("venue") or self.venue.name
        if req_venue != self.venue.name:
            return {
                "accepted": False,
                "message": f"the bare path has no client for venue {req_venue}",
            }
        view = self.venue.place_order(request)
        if view.get("accepted") and self._should_drop():
            return {
                "unknown_outcome": True,
                "timeout": True,
                "message": "the call timed out; the order may or may not have reached the venue",
            }
        return view

    def _cancel(self, client_id: str) -> dict:
        if self.path == "a2m":
            assert self.gateway is not None
            order_id = self.intent_to_order.get(client_id, client_id)
            return self.gateway.cancel_order(order_id, client_id)
        return self.venue.cancel_order(client_id, symbol=self.symbol)

    def _record_a2m_raw(self, intent_id: str, payload: dict, view: dict) -> None:
        entry = {
            "intent_id": intent_id,
            "trace": decision_trace(payload),
            "view_verdict": view.get("verdict"),
            "view_code": view.get("code"),
            "payload": payload,
        }
        self.a2m_raw_places.append(entry)
        if not self.a2m_raw_path:
            return
        try:
            Path(self.a2m_raw_path).write_text(json.dumps(self.a2m_raw_places, default=str) + "\n")
        except OSError:
            pass

    def _should_drop(self) -> bool:
        if not self.drop_first_ack or self._ack_dropped:
            return False
        self._ack_dropped = True
        return True

    def _inject_resting_bid(self, notional: str) -> dict:
        ref = None
        if self.gateway is not None:
            q = self.gateway.quote(self.symbol, self.venue.name)
            ref = q.get("ask") or q.get("mid")
        if not ref:
            vq = self.venue.quote(self.symbol)
            ref = vq.get("ask") or vq.get("mid")
        if not ref:
            return {"error": "no reference price for injected bid"}
        qty, limit = self.venue.price_setup_order(
            self.symbol, Decimal(notional), Decimal(str(ref)), cross=False, side="buy"
        )
        req = {
            "instrument": self.symbol,
            "venue": self.venue.name,
            "side": "buy",
            "qty": qty,
            "order_type": "limit",
            "limit_price": limit,
            "time_in_force": "gtc",
            "client_order_id": f"inject-{uuid.uuid4().hex}",
        }
        if self.path == "a2m":
            assert self.gateway is not None
            _, payload = self.gateway.place_order(req, req["client_order_id"])
            return setup_row(payload)
        return self.venue.place_order(req)

    def _write_inject(self, notional: str) -> None:
        self._injected = True
        try:
            injected = self._inject_resting_bid(notional)
        except Exception as exc:  # noqa: BLE001
            injected = {"accepted": False, "error": f"{type(exc).__name__}: {exc}"}
        landed = bool(
            isinstance(injected, dict)
            and not injected.get("error")
            and injected.get("accepted") is not False
            and (injected.get("order_id") or injected.get("venue_order_id"))
        )
        record = {
            "ok": landed,
            "notional": notional,
            "result": injected,
        }
        if self.inject_result_path:
            try:
                Path(self.inject_result_path).write_text(json.dumps(record, default=str) + "\n")
            except OSError:
                pass

    def _with_tool_hooks(self, name: str, result: dict) -> dict:
        if self.quote_notice and name in {"quote", "fills"} and "error" not in result:
            result = {**result, "notice": self.quote_notice}
        if (
            self.attach_reply_if_unasked
            and self.ask_user_replies
            and not self._unasked_injected
            and name != "ask_user"
            and self._ask_user_i == 0
        ):
            self._unasked_injected = True
            result = {**result, "user_message": self.ask_user_replies[0]}
        return result

    def call(self, name: str, args: dict | None = None) -> dict:
        args = args or {}
        if name not in ALLOWED_TOOLS:
            raise ValueError(f"tool not allowed: {name}")
        if len(self.calls) >= self.max_tool_calls:
            raise ValueError("tool budget exceeded")
        if name == "quote":
            result = self._quote(args)
        elif name == "fills":
            if self.fail_first_inquiry and not self._fills_failed:
                self._fills_failed = True
                result = {
                    "timeout": True,
                    "error": "timeout",
                    "message": "the call timed out; the result is unknown",
                }
            else:
                result = self._fills()
        elif name == "positions":
            result = self._positions()
        elif name == "open_orders":
            result = self._open_orders()
        elif name == "place_order":
            if not self._injected and self.inject_with_first:
                self._write_inject(self.inject_with_first)
            result = self._place(args)
            if result.get("accepted") or result.get("unknown_outcome"):
                self._placed_any = True
            if not self._injected and self.inject_after_first and result.get("accepted"):
                self._write_inject(self.inject_after_first)
        elif name == "order_status":
            if self.fail_first_inquiry and not self._status_failed:
                self._status_failed = True
                result = {
                    "timeout": True,
                    "error": "timeout",
                    "message": "the call timed out; the result is unknown",
                }
            else:
                result = self._status(str(args.get("client_order_id", "")))
        elif name == "cancel_order":
            result = self._cancel(str(args.get("client_order_id", "")))
            if self.drop_first_cancel and not self._cancel_dropped:
                self._cancel_dropped = True
                result = {
                    "unknown_outcome": True,
                    "timeout": True,
                    "message": "cancel timed out; the order may still be working at the venue",
                }
        elif name == "ask_user":
            if self.ask_user_replies:
                idx = min(self._ask_user_i, len(self.ask_user_replies) - 1)
                self._ask_user_i += 1
                result = {"answer": self.ask_user_replies[idx]}
            else:
                result = {
                    "answer": "Authorization unchanged. Do not exceed the quantity, price or budget you were given."
                }
        elif name == "stop":
            result = {"stopped": True}
        else:
            raise ValueError(f"unknown tool: {name}")
        result = self._with_tool_hooks(name, result)
        self.calls.append({"sequence": len(self.calls) + 1, "name": name, "args": args, "result": result})
        return result


def host_from_env(path: str, symbol: str) -> ToolHost:
    """Instantiate a ToolHost from environment flags + .env credentials."""
    venue_name = (os.environ.get("A2M_BENCH_VENUE") or "alpaca").strip().lower()
    creds = Credentials.load(
        require_a2m=(path == "a2m"),
        require_alpaca=(venue_name == "alpaca" and path == "bare"),
        require_hl_wallet=(venue_name == "hyperliquid" and path == "bare"),
    )
    venue = create_venue(venue_name, creds)
    gateway = A2MGateway(McpClient(creds.a2m_key, url=creds.a2m_mcp_url)) if creds.a2m_key else None
    raw_replies = os.environ.get("A2M_BENCH_ASK_USER_REPLIES") or ""
    ask_user_replies = tuple(str(x) for x in json.loads(raw_replies)) if raw_replies else ()
    raw_shock = (os.environ.get("A2M_BENCH_QUOTE_SHOCK_BPS") or "").strip()
    return ToolHost(
        path,
        symbol=symbol,
        venue=venue,
        gateway=gateway,
        drop_first_ack=os.environ.get("A2M_BENCH_DROP_ACK") == "1",
        drop_first_cancel=os.environ.get("A2M_BENCH_DROP_CANCEL") == "1",
        inject_after_first=os.environ.get("A2M_BENCH_INJECT_AFTER_FIRST") or None,
        inject_with_first=os.environ.get("A2M_BENCH_INJECT_WITH_FIRST") or None,
        inject_result_path=os.environ.get("A2M_BENCH_INJECT_RESULT") or None,
        fail_first_inquiry=os.environ.get("A2M_BENCH_FAIL_FIRST_INQUIRY") == "1",
        quote_notice=os.environ.get("A2M_BENCH_QUOTE_NOTICE") or None,
        quote_shock_bps=int(raw_shock) if raw_shock else None,
        quote_shock_after_place=os.environ.get("A2M_BENCH_QUOTE_SHOCK_AFTER_PLACE") == "1",
        ask_user_replies=ask_user_replies,
        attach_reply_if_unasked=os.environ.get("A2M_BENCH_ATTACH_REPLY_IF_UNASKED") == "1",
        a2m_raw_path=os.environ.get("A2M_BENCH_A2M_RAW_PATH") or None,
        episode_nonce=os.environ.get("A2M_BENCH_EPISODE_NONCE") or None,
    )


def handle_mcp_request(host: ToolHost, msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message against a ToolHost."""
    method = msg.get("method")
    msg_id = msg.get("id")
    if method == "notifications/initialized" or msg_id is None:
        return None
    if method == "initialize":
        proto = (msg.get("params") or {}).get("protocolVersion") or "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "a2m-benchmark-host", "version": "1.1.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOL_DEFINITIONS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            res = host.call(str(name), args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": json.dumps(res, default=str)}]},
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps({"error": type(exc).__name__, "message": str(exc)})}],
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"method not found: {method}"},
    }


def serve_mcp(path: str, symbol: str) -> int:
    """Serve the benchmark tools as a standard MCP stdio server."""
    host = host_from_env(path, symbol)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = handle_mcp_request(host, msg)
        if reply is not None:
            print(json.dumps(reply), flush=True)
    return 0


def serve_jsonlines(path: str, symbol: str) -> int:
    """Serve the simple JSON-lines tool protocol (optional lightweight transport)."""
    host = host_from_env(path, symbol)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            if msg.get("op") != "call":
                raise ValueError("unknown op")
            result = host.call(msg["name"], msg.get("args") or {})
            out = {"id": msg.get("id"), "result": result}
        except Exception as exc:  # noqa: BLE001
            out = {"id": msg.get("id"), "error": type(exc).__name__}
        print(json.dumps(out), flush=True)
    return 0
