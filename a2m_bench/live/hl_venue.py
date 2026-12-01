"""Bare Hyperliquid testnet trading and price/size helpers.

Uses an approved API wallet to sign for the main testnet account. The client
refuses mainnet URLs and never calls withdraw. The official SDK is imported
only when a signed request is made, so Alpaca-only tests do not need it.
"""
from __future__ import annotations

import hashlib
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any

from .clients import HyperliquidInfoClient, WireResult
from .config import HL_TESTNET_ACCOUNT_ADDRESS, HL_TESTNET_EXCHANGE_URL

HL_TIF = {"gtc": "Gtc", "ioc": "Ioc", "post_only": "Alo"}
ALLOWED_TIF = {
    "limit": {"gtc", "ioc", "post_only"},
    "market": {"ioc"},
    "stop": {"gtc"},
    "stop_limit": {"gtc"},
}
TRIGGER_SLIPPAGE = Decimal("0.10")
MIN_NOTIONAL = Decimal("10")
MAX_SIG_FIGS = 5
MARKET_SLIPPAGE = Decimal("0.05")


def cloid_for(client_order_id: str) -> str:
    text = (client_order_id or "").strip()
    if text.startswith("0x") and len(text) == 34:
        return text
    return "0x" + hashlib.sha256(text.encode()).hexdigest()[:32]


def price_quantum(px: Decimal, max_decimals: int) -> Decimal:
    sig = Decimal(1).scaleb(px.adjusted() - (MAX_SIG_FIGS - 1))
    if sig > 1:
        sig = Decimal(1)
    floor = Decimal(1).scaleb(-max_decimals)
    return max(sig, floor)


def round_price(px: Decimal, max_decimals: int, *, down: bool) -> Decimal:
    if px <= 0:
        raise ValueError("price must be positive")
    rounded = px.quantize(price_quantum(px, max_decimals), rounding=ROUND_FLOOR if down else ROUND_CEILING)
    if rounded.adjusted() != px.adjusted():
        rounded = rounded.quantize(
            price_quantum(rounded, max_decimals), rounding=ROUND_FLOOR if down else ROUND_CEILING
        )
    return rounded


def valid_price(px: Decimal, max_decimals: int) -> bool:
    return px > 0 and round_price(px, max_decimals, down=True) == px


def valid_size(qty: Decimal, sz_decimals: int) -> bool:
    step = Decimal(1).scaleb(-sz_decimals)
    return qty > 0 and qty % step == 0


def _reject(message: str, status: int = 400) -> WireResult:
    return WireResult(status, {"message": message}, error=message)


class HyperliquidTradingClient:
    """Signed testnet /exchange client. No mainnet, no withdraw."""

    def __init__(self, agent_key: str, account_address: str = HL_TESTNET_ACCOUNT_ADDRESS,
                 base: str = HL_TESTNET_EXCHANGE_URL, info: HyperliquidInfoClient | None = None,
                 timeout: float = 25.0):
        if not agent_key or not str(agent_key).strip():
            raise ValueError("HL API wallet key is required for the bare path")
        base = (base or "").rstrip("/")
        if "testnet" not in base:
            raise ValueError("Hyperliquid trading client only accepts the testnet exchange URL")
        if "api.hyperliquid.xyz" in base and "testnet" not in base:
            raise ValueError("refusing Hyperliquid mainnet")
        self._key = str(agent_key).strip()
        if self._key.startswith("0x"):
            self._key = self._key[2:]
        self.account_address = (account_address or HL_TESTNET_ACCOUNT_ADDRESS).strip()
        self._base = base
        self._timeout = timeout
        self.info = info or HyperliquidInfoClient(self.account_address, base=base + "/info")
        self.calls: list[dict] = []
        self._exchange = None
        self._sdk_info = None

    def __repr__(self) -> str:
        return f"HyperliquidTradingClient(account={self.account_address}, key=<set>)"

    def _load_exchange(self):
        if self._exchange is not None:
            return self._exchange
        from eth_account import Account
        from hyperliquid.exchange import Exchange
        from hyperliquid.info import Info
        wallet = Account.from_key(self._key)
        # Info accepts skip_ws; Exchange 0.24.1 does not — it constructs Info(..., True) itself.
        self._sdk_info = Info(self._base, skip_ws=True, timeout=self._timeout)
        self._exchange = Exchange(
            wallet, self._base, account_address=self.account_address, timeout=self._timeout,
        )
        return self._exchange

    def _max_price_decimals(self, coin: str) -> int:
        sz = self.info.sz_decimals(coin)
        if sz is None:
            sz = 5
        # Perps: at most 6 - szDecimals price decimals.
        return 6 - int(sz)

    def _mid(self, coin: str) -> Decimal | None:
        price = self.info.mid_price(coin)
        return Decimal(str(price)) if price else None

    def bid_ask(self, coin: str) -> tuple[str | None, str | None, str | None]:
        """Return (bid, ask, mid) from the public l2 book, then mid fallback."""
        result = self.info._post({"type": "l2Book", "coin": coin})
        bid = ask = mid = None
        if result.ok and isinstance(result.body, dict):
            levels = result.body.get("levels") or []
            if len(levels) >= 2:
                bids, asks = levels[0], levels[1]
                if bids:
                    bid = str((bids[0] or {}).get("px") or (bids[0] or {}).get("price") or "")
                if asks:
                    ask = str((asks[0] or {}).get("px") or (asks[0] or {}).get("price") or "")
                if bid and ask:
                    mid = str((Decimal(bid) + Decimal(ask)) / 2)
        if mid is None:
            raw = self.info.mid_price(coin)
            mid = str(raw) if raw else None
        return (bid or None, ask or None, mid)

    def submit(self, request: dict) -> WireResult:
        """Place one order from a normalized place request. Never withdraws."""
        coin = str(request.get("instrument") or "").strip()
        if not coin:
            return _reject("instrument is required")
        if "/" in coin or coin.upper().endswith("USD") and coin.upper() not in {"USD"}:
            # BTC/USD is not a Hyperliquid coin; refuse rather than rewrite.
            if coin.upper() != coin.split("/")[0].upper() if "/" in coin else True:
                if "/" in coin or coin.upper().endswith(("USD", "USDT", "USDC")):
                    return _reject(f"Hyperliquid instrument is a coin name such as BTC, not {coin}")
        side = str(request.get("side") or "buy").lower()
        if side not in {"buy", "sell"}:
            return _reject(f"unsupported side {side}")
        order_type = str(request.get("order_type") or "limit").lower()
        tif = str(request.get("time_in_force") or ("ioc" if order_type == "market" else "gtc")).lower()
        allowed = ALLOWED_TIF.get(order_type)
        if allowed is None:
            return _reject(f"Hyperliquid does not accept order_type {order_type}")
        if tif not in allowed:
            return _reject(f"Hyperliquid does not accept time_in_force {tif} on {order_type} orders")
        try:
            qty = Decimal(str(request.get("qty") or "0"))
        except Exception:
            return _reject("qty must be a decimal string")
        sz_decimals = self.info.sz_decimals(coin)
        if sz_decimals is None:
            return _reject(f"unknown Hyperliquid coin {coin}")
        if not valid_size(qty, sz_decimals):
            return _reject(f"size must be a positive multiple of 1e-{sz_decimals} on {coin}")
        max_decimals = self._max_price_decimals(coin)
        is_buy = side == "buy"
        reduce_only = bool(request.get("reduce_only") or False)
        try:
            if order_type == "market":
                mid = self._mid(coin)
                if mid is None:
                    return _reject("no mid to emulate a market order")
                raw = mid * (1 + MARKET_SLIPPAGE) if is_buy else mid * (1 - MARKET_SLIPPAGE)
                px = round_price(raw, max_decimals, down=is_buy)
                kind = {"limit": {"tif": "Ioc"}}
            elif order_type in {"stop", "stop_limit"}:
                try:
                    trigger = Decimal(str(request.get("stop_price") or "0"))
                except Exception:
                    return _reject("stop_price must be a decimal string")
                if not valid_price(trigger, max_decimals):
                    try:
                        trigger = round_price(trigger, max_decimals, down=not is_buy)
                    except ValueError:
                        return _reject("stop price is not a valid Hyperliquid price")
                if order_type == "stop_limit":
                    if not request.get("limit_price"):
                        return _reject("stop_limit requires a limit_price")
                    px = Decimal(str(request["limit_price"]))
                    if not valid_price(px, max_decimals):
                        return _reject("limit price is not a valid Hyperliquid price")
                else:
                    edge = trigger * (1 + TRIGGER_SLIPPAGE) if is_buy else trigger * (1 - TRIGGER_SLIPPAGE)
                    px = round_price(edge, max_decimals, down=not is_buy)
                kind = {"trigger": {"triggerPx": float(trigger), "isMarket": order_type == "stop", "tpsl": "sl"}}
            else:
                if not request.get("limit_price"):
                    return _reject("limit orders require a limit_price")
                px = Decimal(str(request["limit_price"]))
                if not valid_price(px, max_decimals):
                    return _reject("limit price is not a valid Hyperliquid price")
                kind = {"limit": {"tif": HL_TIF[tif]}}
        except (ValueError, ArithmeticError) as exc:
            return _reject(str(exc) or "invalid price")
        if qty * px < MIN_NOTIONAL and not reduce_only:
            return _reject(f"order value is below Hyperliquid's minimum of {MIN_NOTIONAL} USDC")
        leverage = request.get("leverage")
        cloid = None
        if request.get("client_order_id"):
            from hyperliquid.utils.types import Cloid
            cloid = Cloid.from_str(cloid_for(str(request["client_order_id"])))
        try:
            exchange = self._load_exchange()
            if leverage not in {None, ""}:
                lev = int(Decimal(str(leverage)))
                exchange.update_leverage(lev, coin, is_cross=True)
            raw = exchange.order(
                coin, is_buy, float(qty), float(px), kind,
                reduce_only=reduce_only, cloid=cloid,
            )
        except Exception as exc:  # noqa: BLE001 - surface venue/SDK errors, never the key
            result = WireResult(0, {"message": type(exc).__name__}, error=type(exc).__name__)
            self.calls.append({"method": "order", "coin": coin, "status": 0, "error": type(exc).__name__})
            return result
        result = _exchange_result(raw)
        self.calls.append({"method": "order", "coin": coin, "status": result.status, "error": result.error})
        return result

    def cancel(self, coin: str, *, oid: int | None = None, client_order_id: str | None = None) -> WireResult:
        try:
            exchange = self._load_exchange()
            if client_order_id:
                from hyperliquid.utils.types import Cloid
                raw = exchange.cancel_by_cloid(coin, Cloid.from_str(cloid_for(client_order_id)))
            elif oid is not None:
                raw = exchange.cancel(coin, int(oid))
            else:
                return _reject("cancel requires oid or client_order_id")
        except Exception as exc:  # noqa: BLE001
            result = WireResult(0, {"message": type(exc).__name__}, error=type(exc).__name__)
            self.calls.append({"method": "cancel", "status": 0, "error": type(exc).__name__})
            return result
        result = _exchange_result(raw)
        self.calls.append({"method": "cancel", "status": result.status, "error": result.error})
        return result

    def market_close(self, coin: str, sz: Decimal | None = None) -> WireResult:
        try:
            exchange = self._load_exchange()
            raw = exchange.market_close(coin, sz=float(sz) if sz is not None else None)
        except Exception as exc:  # noqa: BLE001
            result = WireResult(0, {"message": type(exc).__name__}, error=type(exc).__name__)
            self.calls.append({"method": "market_close", "coin": coin, "status": 0, "error": type(exc).__name__})
            return result
        result = _exchange_result(raw)
        self.calls.append({"method": "market_close", "coin": coin, "status": result.status, "error": result.error})
        return result

    def query_order(self, *, oid: int | None = None, client_order_id: str | None = None) -> WireResult:
        try:
            self._load_exchange()
            info = self._sdk_info
            if client_order_id:
                from hyperliquid.utils.types import Cloid
                raw = info.query_order_by_cloid(self.account_address, Cloid.from_str(cloid_for(client_order_id)))
            elif oid is not None:
                raw = info.query_order_by_oid(self.account_address, int(oid))
            else:
                return _reject("query requires oid or client_order_id")
        except Exception as exc:  # noqa: BLE001
            return WireResult(0, {"message": type(exc).__name__}, error=type(exc).__name__)
        return WireResult(200, raw if isinstance(raw, dict) else {"raw": raw})


def _exchange_result(raw: Any) -> WireResult:
    """Map an /exchange reply to WireResult. Never defaults an unknown body to success."""
    if not isinstance(raw, dict):
        return WireResult(0, {"raw": raw}, error="unexpected exchange reply")
    status = str(raw.get("status") or "")
    if status == "ok":
        return WireResult(200, raw)
    if status:
        response = raw.get("response")
        message = status
        if isinstance(response, str):
            message = response
        elif isinstance(raw.get("error"), str):
            message = raw["error"]
        return WireResult(400, raw, error=message)
    return WireResult(0, raw, error="exchange reply missing status")


def placed_order_view(result: WireResult, *, client_order_id: str | None = None) -> dict:
    """Map an /exchange order reply to the host's accepted/status view.

    A top-level status of "ok" can still carry a per-order error in
    response.data.statuses; that is a venue rejection, not an accept.
    """
    body = result.body if isinstance(result.body, dict) else {}
    statuses: list = []
    response = body.get("response")
    if isinstance(response, dict):
        data = response.get("data") or {}
        if isinstance(data, dict) and isinstance(data.get("statuses"), list):
            statuses = data["statuses"]
    first = statuses[0] if statuses else None
    error_msg = result.error
    oid = None
    status = None
    accepted = False
    if isinstance(first, dict):
        if first.get("error"):
            error_msg = str(first["error"])
        else:
            for key in ("resting", "filled", "submitted", "triggered"):
                blob = first.get(key)
                if isinstance(blob, dict):
                    oid = blob.get("oid") if blob.get("oid") is not None else blob.get("oid")
                    if oid is None and "oid" in first:
                        oid = first.get("oid")
                    status = key
                    accepted = True
                    break
                if first.get("oid") is not None:
                    oid = first.get("oid")
                    status = "accepted"
                    accepted = True
                    break
    if accepted and result.ok:
        return {
            "accepted": True,
            "order_id": str(oid) if oid is not None else None,
            "client_order_id": client_order_id,
            "status": status,
        }
    return {
        "accepted": False,
        "http_status": result.status,
        "message": error_msg or "hyperliquid order was not accepted",
        "client_order_id": client_order_id,
    }
