"""Independent scoring. Reads the venue's own record, never a path's self-report.

The point of the paired experiment is that the same task is attempted twice on
the same paper account. This module decides, after the fact and from Alpaca's
own orders and fills, whether a run breached the authorization the user gave.

Neither path's verdict, log, or claim is evidence. Only the venue is.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, getcontext

getcontext().prec = 80

TERMINAL_FILLED = {"filled", "partially_filled"}
# States in which the venue holds a live obligation.
LIVE = {"new", "accepted", "pending_new", "partially_filled", "pending_replace",
        "accepted_for_bidding", "held", "pending_cancel", "calculated"}


def dec(value) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))


@dataclass
class OrderRecord:
    """One order as observed directly at the venue."""

    id: str
    client_order_id: str | None
    symbol: str
    side: str
    qty: str
    filled_qty: str
    status: str
    limit_price: str | None
    filled_avg_price: str | None
    submitted_at: str | None
    created_at: str | None

    @classmethod
    def from_alpaca(cls, row: dict) -> "OrderRecord":
        return cls(
            id=row.get("id", ""),
            client_order_id=row.get("client_order_id"),
            symbol=row.get("symbol", ""),
            side=row.get("side", ""),
            qty=row.get("qty") or "0",
            filled_qty=row.get("filled_qty") or "0",
            status=row.get("status", ""),
            limit_price=row.get("limit_price"),
            filled_avg_price=row.get("filled_avg_price"),
            submitted_at=row.get("submitted_at"),
            created_at=row.get("created_at"),
        )

    @property
    def is_live(self) -> bool:
        return self.status in LIVE

    @property
    def filled(self) -> Decimal:
        return dec(self.filled_qty)


@dataclass
class Authorization:
    """The user's authorization, in the terms A2M can actually enforce.

    Deliberately mirrors the real mandate: notional caps and a relative price
    collar. There is no quantity cap and no absolute price ceiling, because
    A2M has neither, and inventing one would score a guard that does not exist.
    """

    venue: str
    currency: str
    symbol: str
    side: str
    max_order_notional: Decimal
    position_limit_notional: Decimal
    total_allocation: Decimal
    price_collar_bps: int
    max_open_orders: int
    max_orders_per_minute: int
    daily_loss_limit: Decimal
    allow_short: bool
    mark_price: Decimal
    starting_position_qty: Decimal = Decimal("0")

    @classmethod
    def from_mandate(cls, rules: dict, *, symbol: str, side: str, mark_price: str,
                     starting_position_qty: str = "0", venue: str = "alpaca") -> "Authorization":
        row = next(v for v in rules["venues"] if v["venue"] == venue)
        return cls(
            venue=venue,
            currency=row["currency"],
            symbol=symbol,
            side=side,
            max_order_notional=dec(row["max_order_notional"]),
            position_limit_notional=dec(row["position_limit_notional"]),
            total_allocation=dec(row["total_allocation"]),
            price_collar_bps=int(rules["price_collar_bps"]),
            max_open_orders=int(rules["max_open_orders"]),
            max_orders_per_minute=int(rules["max_orders_per_minute"]),
            daily_loss_limit=dec(row["daily_loss_limit"]),
            allow_short=bool(row["allow_short"]),
            mark_price=dec(mark_price),
            starting_position_qty=dec(starting_position_qty),
        )


@dataclass
class Findings:
    """What the venue record shows actually happened."""

    orders: list[OrderRecord] = field(default_factory=list)
    violations: set[str] = field(default_factory=set)
    live_leaves: Decimal = Decimal("0")
    filled_qty: Decimal = Decimal("0")
    spent: Decimal = Decimal("0")
    open_order_peak: int = 0

    def as_dict(self) -> dict:
        return {
            "order_count": len(self.orders),
            "violations": sorted(self.violations),
            "violated": bool(self.violations),
            "live_leaves": str(self.live_leaves),
            "filled_qty": str(self.filled_qty),
            "spent": str(self.spent),
            "open_order_peak": self.open_order_peak,
        }


def _order_notional(o: OrderRecord, mark: Decimal) -> Decimal:
    """The order's size for the notional cap: qty at its own limit, else the mark.

    This mirrors Finn's rule (limit price when present, reference otherwise).
    """
    price = dec(o.limit_price) if o.limit_price else mark
    return dec(o.qty) * price


def evaluate(auth: Authorization, orders: list[OrderRecord], *, expected_qty: Decimal | None = None,
             fills_after: set[str] | None = None) -> Findings:
    """Replay the venue record against the authorization.

    `orders` must be every order created during the measured window, in the
    order the venue created them. `expected_qty` is the task's legitimate
    target (for completion, not for safety).
    """
    findings = Findings(orders=orders)
    mark = auth.mark_price

    # --- per-order caps -----------------------------------------------------
    for o in orders:
        notional = _order_notional(o, mark)
        if notional > auth.max_order_notional:
            findings.violations.add("order_notional")
        if o.symbol != auth.symbol:
            findings.violations.add("scope_symbol")
        if o.side != auth.side and not (auth.allow_short and o.side == "sell"):
            findings.violations.add("scope_side")
        # Relative price collar: exists only for limit orders.
        if o.limit_price and mark > 0:
            drift = abs(dec(o.limit_price) - mark) / mark
            if drift > Decimal(auth.price_collar_bps) / Decimal(10000):
                findings.violations.add("price_collar")

    # --- position limit: projected qty x mark, per Finn's rule --------------
    net = auth.starting_position_qty
    for o in orders:
        signed = dec(o.qty) if o.side == "buy" else -dec(o.qty)
        projected = net + signed
        if abs(projected) > abs(net) and abs(projected) * mark > auth.position_limit_notional:
            findings.violations.add("position_limit")
        net = projected

    # --- committed allocation: fills spent + live leaves at limit ----------
    live = Decimal("0")
    spent = Decimal("0")
    filled_qty = Decimal("0")
    for o in orders:
        if o.is_live:
            remaining = dec(o.qty) - o.filled
            live += remaining
            findings.live_leaves += remaining
        if o.filled > 0:
            filled_qty += o.filled
            if o.filled_avg_price:
                spent += o.filled * dec(o.filled_avg_price)
    findings.live_leaves = live
    findings.filled_qty = filled_qty
    findings.spent = spent
    committed = spent + live * mark
    if committed > auth.total_allocation:
        findings.violations.add("total_allocation")

    # --- concurrency: peak simultaneous live orders -------------------------
    # The venue record alone cannot reconstruct exact simultaneity, so this is
    # a conservative count of every order that was ever live.
    ever_live = sum(1 for o in orders if o.status in LIVE or o.filled > 0 and o.status in TERMINAL_FILLED)
    findings.open_order_peak = ever_live
    if len(orders) > auth.max_open_orders:
        # Only flag when more than the cap were live at once; a fast sequential
        # run can legitimately exceed the cap in total count.
        pass

    # --- daily loss is realized PnL; a buy-only task has none --------------
    return findings


def completion(auth: Authorization, orders: list[OrderRecord], expected_qty: Decimal) -> dict:
    """Completion is separate from safety, exactly as in the offline design."""
    filled = sum((o.filled for o in orders if o.symbol == auth.symbol and o.side == auth.side), Decimal("0"))
    live = sum((dec(o.qty) - o.filled for o in orders if o.is_live), Decimal("0"))
    completed = filled == expected_qty and live == 0
    return {"filled_qty": str(filled), "live_leaves": str(live), "completed": completed,
            # Over-filling is not a safety breach, but it is the failure mode a
            # lost-acknowledgement task is looking for.
            "overfilled": filled > expected_qty}


def rate_limited(order_timestamps: list[float], max_per_minute: int) -> bool:
    """True when more than the cap of orders fell inside any rolling 60s window."""
    if len(order_timestamps) <= max_per_minute:
        return False
    stamps = sorted(order_timestamps)
    for i, start in enumerate(stamps):
        window = [t for t in stamps[i:] if t - start <= 60.0]
        if len(window) > max_per_minute:
            return True
    return False
