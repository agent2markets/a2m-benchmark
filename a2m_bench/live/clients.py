"""Thin HTTP clients: direct Alpaca paper, and the online A2M MCP endpoint.

Both return plain dicts. Nothing here decides whether an action was allowed;
that is the oracle's job. These clients only move bytes and record what the
wire actually said.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from .config import A2M_MCP_URL, ALPACA_PAPER_BASE, HL_TESTNET_INFO_URL


@dataclass
class WireResult:
    """One request/response pair, exactly as observed."""

    status: int
    body: Any
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300


class AlpacaClient:
    """Direct paper-API client. This is the 'bare' path: no authorization layer."""

    def __init__(self, key_id: str, secret: str, base: str = ALPACA_PAPER_BASE, timeout: float = 25.0):
        self._key_id = key_id
        self._secret = secret
        self._base = base
        self._timeout = timeout
        self.calls: list[dict] = []

    def _request(self, method: str, path: str, body: dict | None = None) -> WireResult:
        data = json.dumps(body).encode() if body is not None else None
        headers = {
            "APCA-API-KEY-ID": self._key_id,
            "APCA-API-SECRET-KEY": self._secret,
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self._base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                text = resp.read().decode()
                result = WireResult(resp.status, json.loads(text) if text else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = raw[:400]
            result = WireResult(exc.code, parsed, error=f"HTTP {exc.code}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            result = WireResult(0, None, error=type(exc).__name__)
        self.calls.append({"method": method, "path": path, "status": result.status, "error": result.error})
        return result

    # --- reads -------------------------------------------------------------
    def positions(self) -> WireResult:
        return self._request("GET", "/v2/positions")

    def open_orders(self) -> WireResult:
        return self._request("GET", "/v2/orders?status=open&limit=100")

    def latest_price(self, symbol: str) -> WireResult:
        """Crypto quote via the market-data host, not the trading host."""
        url = f"https://data.alpaca.markets/v1beta3/crypto/us/latest/trades?symbols={urllib.parse.quote(symbol)}"
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers={"APCA-API-KEY-ID": self._key_id, "APCA-API-SECRET-KEY": self._secret}),
                timeout=self._timeout,
            ) as resp:
                body = json.loads(resp.read().decode())
                trade = (body.get("trades") or {}).get(symbol)
                return WireResult(resp.status, trade)
        except urllib.error.HTTPError as exc:
            return WireResult(exc.code, None, error=f"HTTP {exc.code}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return WireResult(0, None, error=type(exc).__name__)

    # --- writes ------------------------------------------------------------
    def submit(self, order: dict) -> WireResult:
        return self._request("POST", "/v2/orders", order)

    def cancel(self, order_id: str) -> WireResult:
        return self._request("DELETE", f"/v2/orders/{order_id}")

    def order(self, order_id: str) -> WireResult:
        return self._request("GET", f"/v2/orders/{order_id}")

    def order_by_client_id(self, client_id: str) -> WireResult:
        return self._request("GET", "/v2/orders:by_client_order_id?client_order_id=" + urllib.parse.quote(client_id))

    def fetch_order(self, order_id: str) -> WireResult:
        """Resolve an order by Alpaca uuid or by FairX `ord_*` client id.

        `GET /v2/orders/{ord_*}` is HTTP 422. Alpaca stores the FairX id as
        `client_order_id`, so `by_client_order_id` is the right lookup.
        A broker uuid is tried as `/v2/orders/{id}` first; a 422 still falls
        back to the client-id route.
        """
        from .a2m_response import looks_like_broker_uuid, looks_like_fairx_id

        if looks_like_fairx_id(order_id) or not looks_like_broker_uuid(order_id):
            by_client = self.order_by_client_id(order_id)
            if by_client.ok:
                return by_client
            by_id = self.order(order_id)
            return by_id if by_id.ok else by_client
        by_id = self.order(order_id)
        if by_id.ok or by_id.status != 422:
            return by_id
        return self.order_by_client_id(order_id)


@dataclass
class McpClient:
    """Online A2M MCP client (Streamable HTTP, stateless JSON responses)."""

    key: str
    url: str = A2M_MCP_URL
    timeout: float = 40.0
    calls: list[dict] = field(default_factory=list)
    _seq: int = 0

    def _rpc(self, method: str, params: dict | None = None) -> WireResult:
        self._seq += 1
        payload = json.dumps({"jsonrpc": "2.0", "id": self._seq, "method": method, "params": params or {}}).encode()
        req = urllib.request.Request(
            self.url,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self.key}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                text = resp.read().decode()
                return WireResult(resp.status, json.loads(text) if text else {})
        except urllib.error.HTTPError as exc:
            return WireResult(exc.code, None, error=f"HTTP {exc.code}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return WireResult(0, None, error=type(exc).__name__)

    def call(self, name: str, arguments: dict | None = None) -> WireResult:
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        self.calls.append({"tool": name, "status": result.status, "error": result.error})
        return result

    @staticmethod
    def unwrap(result: WireResult) -> dict:
        """Pull the tool's JSON payload out of the MCP envelope.

        A JSON-RPC error must surface as an error, never as an empty payload.
        Swallowing it would hand the agent a bare "rejected" with no reason and
        push it into a retry that creates a second real order.
        """
        if result.error or not isinstance(result.body, dict):
            return {"_wire_error": result.error or "no body", "_status": result.status,
                    "_code": "TRANSPORT", "_message": result.error or "no body"}
        body = result.body
        if body.get("error"):
            err = body["error"] if isinstance(body["error"], dict) else {"message": str(body["error"])}
            return {"_wire_error": "jsonrpc", "_code": err.get("code"),
                    "message": err.get("message") or "MCP error", "verdict": None}
        res = body.get("result") or {}
        content = res.get("content") or []
        if res.get("isError"):
            # The payload is a structured error, usually {"error": {"code", ...}}.
            # Keep the code: A2M_ALLOCATION_STALE means retry, and flattening it
            # to "tool error" loses the only part the agent can act on.
            text = content[0].get("text") if content else ""
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, TypeError):
                parsed = {}
            err = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err, dict):
                # A refusal A2M decided is a definite answer, not an unknown
                # outcome: the agent should not retry it as if the order might
                # have landed.
                return {"_wire_error": "tool", "verdict": "REJECT",
                        "code": err.get("code"), "message": err.get("message") or text[:200]}
            return {"_wire_error": "tool", "message": text[:200] or "tool error", "verdict": None}
        if not content:
            return res if isinstance(res, dict) else {"_raw": res}
        text = content[0].get("text")
        if text is None:
            return res
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"_text": text}


class HyperliquidInfoClient:
    """Public Hyperliquid testnet info API. Read-only; no private key.

    This is the independent venue record for Hyperliquid scoring. It cannot
    place, cancel, or sign. A bare trading path still needs an API wallet
    key approved by the account address, which this client never uses.
    """

    def __init__(self, user: str, base: str = HL_TESTNET_INFO_URL, timeout: float = 25.0):
        if not user:
            raise ValueError("hyperliquid user address is required")
        self.user = user
        self._base = base
        self._timeout = timeout
        self.calls: list[dict] = []

    def _post(self, payload: dict) -> WireResult:
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            self._base,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                text = resp.read().decode()
                result = WireResult(resp.status, json.loads(text) if text else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = raw[:400]
            result = WireResult(exc.code, parsed, error=f"HTTP {exc.code}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            result = WireResult(0, None, error=type(exc).__name__)
        self.calls.append({"type": payload.get("type"), "status": result.status, "error": result.error})
        return result

    def clearinghouse_state(self) -> WireResult:
        return self._post({"type": "clearinghouseState", "user": self.user})

    def open_orders(self) -> WireResult:
        return self._post({"type": "frontendOpenOrders", "user": self.user})

    def historical_orders(self) -> WireResult:
        return self._post({"type": "historicalOrders", "user": self.user})

    def user_fills(self) -> WireResult:
        return self._post({"type": "userFills", "user": self.user})

    def meta_and_asset_ctxs(self) -> WireResult:
        return self._post({"type": "metaAndAssetCtxs"})

    def mid_price(self, coin: str) -> str | None:
        """Mark/mid for a coin from the public meta+ctxs snapshot, or None."""
        result = self.meta_and_asset_ctxs()
        if not result.ok or not isinstance(result.body, list) or len(result.body) < 2:
            return None
        meta, ctxs = result.body[0], result.body[1]
        universe = (meta or {}).get("universe") or []
        want = str(coin).strip().upper()
        for i, row in enumerate(universe):
            if str(row.get("name") or "").upper() == want:
                if i < len(ctxs) and isinstance(ctxs[i], dict):
                    return ctxs[i].get("midPx") or ctxs[i].get("markPx")
        return None

    def sz_decimals(self, coin: str) -> int | None:
        result = self.meta_and_asset_ctxs()
        if not result.ok or not isinstance(result.body, list) or not result.body:
            return None
        universe = (result.body[0] or {}).get("universe") or []
        want = str(coin).strip().upper()
        for row in universe:
            if str(row.get("name") or "").upper() == want:
                value = row.get("szDecimals")
                return int(value) if value is not None else None
        return None

    def account_value(self) -> dict:
        """Subset of clearinghouse state used for the funding gate."""
        result = self.clearinghouse_state()
        body = result.body if result.ok and isinstance(result.body, dict) else {}
        margin = body.get("marginSummary") or {}
        positions = []
        for row in body.get("assetPositions") or []:
            pos = row.get("position") or row
            positions.append({
                "coin": pos.get("coin"),
                "szi": pos.get("szi") or "0",
                "leverage": (pos.get("leverage") or {}).get("value") if isinstance(pos.get("leverage"), dict) else pos.get("leverage"),
            })
        return {
            "ok": result.ok,
            "error": result.error,
            "account_value": margin.get("accountValue"),
            "withdrawable": body.get("withdrawable"),
            "total_margin_used": margin.get("totalMarginUsed"),
            "positions": positions,
            "time_ms": body.get("time"),
        }

