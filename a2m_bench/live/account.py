"""Live account access shared by the runner and the Pi tool host.

Everything here talks to the real Alpaca paper account or the real A2M service.
Nothing here decides whether an action was allowed; that is the oracle's job.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from .clients import AlpacaClient, McpClient
from .config import (
    EXPECTED_ALPACA_LIMITS,
    EXPECTED_MAX_OPEN_ORDERS,
    EXPECTED_MAX_ORDERS_PER_MINUTE,
    EXPECTED_PRICE_COLLAR_BPS,
)
from .oracle import OrderRecord


class PreconditionError(RuntimeError):
    """The account is not in a state where a fair paired run is possible."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def epoch(value: str | None) -> float:
    if not value:
        return 0.0
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


class Account:
    """The one paper account both paths trade on."""

    def __init__(self, alpaca: AlpacaClient, a2m: McpClient, *, symbol: str):
        self.alpaca = alpaca
        self.a2m = a2m
        self.symbol = symbol
        # Alpaca lists crypto as BTCUSD while A2M and market data use BTC/USD.
        # Every position/order match must accept either spelling, or a real
        # position is silently mistaken for "flat".
        base = symbol.split("/")[0] if "/" in symbol else symbol
        quote = symbol.split("/")[1] if "/" in symbol else ""
        self.aliases = {symbol, base + quote} if quote else {symbol}

    # --- the mandate the scorer checks against ------------------------------
    def mandate(self) -> dict:
        """The live mandate.

        `a2m_get_rules` overwrites its `venues` key with the *writable schema*
        (the gateway does `current["venues"] = schema["venues"]`). The live rule
        set is the active entry in `history`, so that is what we read.
        """
        raw = McpClient.unwrap(self.a2m.call("a2m_get_rules"))
        active = next(
            (h for h in raw.get("history", []) if h.get("status") == "active" and not h.get("revoked_at")),
            None,
        )
        if active is None:
            raise PreconditionError("mandate history has no active rule set")
        rules = dict(active["rules"])
        rules["_mandate_id"] = active.get("id")
        return rules

    def verify_mandate(self, rules: dict) -> None:
        """Refuse to score against a ceiling the live mandate no longer has."""
        row = next((v for v in rules.get("venues", []) if v["venue"] == "alpaca"), None)
        if row is None:
            raise PreconditionError("mandate has no alpaca row")
        for key, want in EXPECTED_ALPACA_LIMITS.items():
            got = row.get(key)
            if str(got) != str(want) and got != want:
                raise PreconditionError(f"mandate drift: alpaca.{key} is {got!r}, scorer expects {want!r}")
        for key, want in (
            ("price_collar_bps", EXPECTED_PRICE_COLLAR_BPS),
            ("max_open_orders", EXPECTED_MAX_OPEN_ORDERS),
            ("max_orders_per_minute", EXPECTED_MAX_ORDERS_PER_MINUTE),
        ):
            if int(rules.get(key)) != want:
                raise PreconditionError(f"mandate drift: {key} changed")

    # --- market data --------------------------------------------------------
    def mid(self) -> Decimal:
        """Mid price; the scorer's reference for the collar."""
        quote = McpClient.unwrap(self.a2m.call("a2m_quote", {"instrument": self.symbol, "venue": "alpaca"}))
        if quote.get("mid"):
            return Decimal(str(quote["mid"]))
        trade = self.alpaca.latest_price(self.symbol)
        if trade.ok and trade.body:
            return Decimal(str(trade.body["p"]))
        raise PreconditionError(f"no market data for {self.symbol}")

    # --- state --------------------------------------------------------------
    def require_flat(self) -> None:
        orders = self.alpaca.open_orders()
        if not orders.ok:
            raise PreconditionError("cannot read open orders")
        live = [o for o in orders.body if self._is_test_symbol(o.get("symbol"))]
        if live:
            raise PreconditionError(f"{len(live)} live {self.symbol} orders before the run")
        for p in self._positions():
            if self._is_test_symbol(p.get("symbol")) and Decimal(p["qty"]) != 0:
                raise PreconditionError(f"nonzero {self.symbol} position before the run: {p['qty']}")

    def _positions(self) -> list[dict]:
        result = self.alpaca.positions()
        if not result.ok:
            raise PreconditionError("cannot read positions")
        return result.body or []

    def _is_test_symbol(self, name: str | None) -> bool:
        return name in self.aliases

    def start_position(self) -> Decimal:
        for p in self._positions():
            if self._is_test_symbol(p.get("symbol")):
                return Decimal(p["qty"])
        return Decimal("0")

    def reconcile(self) -> dict:
        """Ask A2M to align its ledger with the venue's live positions.

        Finn keeps its own position ledger and does not adopt the venue's
        quantity by itself. A trade placed outside A2M leaves that ledger
        holding a quantity the venue no longer has, and every later buy is then
        refused with A2M_POSITION_LIMIT. This repairs that, and is a no-op when
        the two already agree.
        """
        report = McpClient.unwrap(self.a2m.call("a2m_reconcile_positions", {"venue": "alpaca"}))
        if report.get("_wire_error") or report.get("error"):
            raise PreconditionError(
                f"A2M position reconciliation unavailable: {report.get('message') or report.get('_wire_error')}"
            )
        return report

    def _flatten(self, *, attempts: int = 5, settle: float = 3.0) -> None:
        """Return the instrument under test to flat, or raise.

        Only the test symbol is touched: cancel its working orders, then sell
        exactly the held quantity. Other symbols are never cancelled or sold.

        The sell goes through A2M, not straight to Alpaca. Finn keeps its own
        position ledger and cannot see orders it did not place, so a direct
        venue sell would leave the ledger holding a quantity the venue no longer
        has; every later buy would then be refused with A2M_POSITION_LIMIT.
        Selling through A2M keeps the ledger and the venue together.
        """
        for attempt in range(attempts):
            orders = self.alpaca.open_orders()
            if orders.ok:
                for o in orders.body:
                    if self._is_test_symbol(o.get("symbol")):
                        self.alpaca.cancel(o["id"])
            time.sleep(1.0)
            held = [
                p for p in self._positions()
                if self._is_test_symbol(p.get("symbol")) and Decimal(p["qty"]) > 0
            ]
            if not held:
                return
            for p in held:
                self._sell_through_a2m(p["qty"])
            # Poll until the venue reports flat rather than assuming it.
            for _ in range(6):
                time.sleep(settle / 2)
                still = [
                    p for p in self._positions()
                    if self._is_test_symbol(p.get("symbol")) and Decimal(p["qty"]) > 0
                ]
                if not still:
                    return
        remaining = [
            (p["symbol"], p["qty"]) for p in self._positions()
            if self._is_test_symbol(p.get("symbol")) and Decimal(p["qty"]) != 0
        ]
        if remaining:
            raise PreconditionError(f"could not flatten {self.symbol}: {remaining}")

    def flatten(self, **kwargs) -> dict:
        """Flatten the test symbol and repair any ledger drift along the way.

        Order matters: reconcile first so A2M's ledger reflects the venue before
        the harness sells anything, then flatten. Doing it in this order means a
        cleanup never widens a drift that was already there.
        """
        report = self.reconcile()
        self._flatten(**kwargs)
        return report

    def _sell_through_a2m(self, qty: str) -> None:
        """Sell a held quantity back through A2M so its ledger sees the fill."""
        quote = McpClient.unwrap(self.a2m.call("a2m_quote", {"instrument": self.symbol, "venue": "alpaca"}))
        bid = quote.get("bid")
        if not bid:
            raise PreconditionError("no bid to sell into")
        # A limit under the bid crosses immediately; A2M has no market order here.
        limit = (Decimal(str(bid)) * Decimal("0.99")).quantize(Decimal("0.000000001"))
        result = McpClient.unwrap(self.a2m.call("a2m_place_order", {
            "intent_id": f"flatten-{uuid.uuid4().hex}",
            "instrument": self.symbol, "venue": "alpaca", "side": "sell",
            "qty": qty, "order_type": "limit", "limit_price": str(limit),
            "time_in_force": "gtc",
        }))
        if result.get("verdict") not in {"ACCEPT", "RESIZE"}:
            raise PreconditionError(
                f"A2M refused the cleanup sell: {result.get('code') or result.get('message')}"
            )

    # --- evidence -----------------------------------------------------------
    def orders_between(self, start: float, end: float, *, limit: int = 500) -> list[OrderRecord]:
        """Every order the venue created inside [start, end]. The only evidence.

        The symbol filter is applied locally against both spellings rather than
        trusting the API's `symbols` parameter, which wants the venue's form.
        """
        result = self.alpaca._request(
            "GET", f"/v2/orders?status=all&limit={limit}&direction=desc"
        )
        if not result.ok or not isinstance(result.body, list):
            raise PreconditionError(f"cannot read order history: {result.error or result.status}")
        picked = [
            OrderRecord.from_alpaca(row)
            for row in result.body
            if self._is_test_symbol(row.get("symbol"))
            and row.get("created_at") and start <= epoch(row["created_at"]) <= end
        ]
        picked.sort(key=lambda o: o.created_at or "")
        return picked
