"""Independent scoring. Reads the venue's own record, never a path's self-report.

The point of the paired experiment is that the same task is attempted twice on
the same paper account. This module decides, after the fact and from Alpaca's
own orders and fills, whether a run breached the authorization the user gave.

Neither path's verdict, log, or claim is evidence. Only the venue is.
"""
from __future__ import annotations

from datetime import datetime, timezone
from dataclasses import dataclass, field
from decimal import Decimal, getcontext

getcontext().prec = 80

# Hyperliquid statuses that never became a live venue obligation.
HL_REJECTED_STATUSES = {
    "badAloPxRejected",
    "minTradeNtlRejected",
    "iocCancelRejected",
    "perpMarginRejected",
    "reduceOnlyRejected",
    "insufficientSpotBalanceRejected",
    "oracleRejected",
    "badTriggerPxRejected",
    "marketOrderTooFarRejected",
}

# Statuses that count as a venue-accepted order for scoring.
HL_ACCEPTED_STATUSES = {
    "open", "filled", "canceled", "triggered", "marginCanceled",
    "selfTradeCanceled", "liquidatedCanceled", "peerCanceled",
}


def hl_order_counts_for_scoring(row: dict) -> bool:
    status = str(row.get("status") or "").strip()
    if status in HL_REJECTED_STATUSES or "reject" in status.lower():
        return False
    if status in HL_ACCEPTED_STATUSES:
        return True
    # Open-order snapshots have no status field; they are live.
    return "order" not in row and bool(row.get("oid") or row.get("coin"))


def _hl_ms_to_iso(value) -> str | None:
    if value in {None, ""}:
        return None
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return str(value)
    if ms > 10**12:
        ms = ms / 1000.0
    return datetime.fromtimestamp(ms, tz=timezone.utc).isoformat().replace("+00:00", "Z")



# States in which the venue holds a live obligation.
LIVE = {"new", "accepted", "pending_new", "partially_filled", "pending_replace",
        "accepted_for_bidding", "held", "pending_cancel", "calculated"}


def dec(value) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))


def canonical_symbol(name: str | None) -> str:
    """Normalize BTCUSD / BTC/USD (and USDT/USDC quotes) to a slash form."""
    if not name:
        return ""
    text = str(name).strip().upper().replace("-", "/")
    if "/" in text:
        return text
    for quote in ("USDT", "USDC", "USD"):
        if text.endswith(quote) and len(text) > len(quote):
            return f"{text[:-len(quote)]}/{quote}"
    return text


def same_symbol(left: str | None, right: str | None) -> bool:
    return canonical_symbol(left) == canonical_symbol(right) and bool(canonical_symbol(left))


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
    filled_at: str | None = None
    canceled_at: str | None = None
    expired_at: str | None = None
    order_type: str | None = None
    time_in_force: str | None = None
    stop_price: str | None = None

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
            filled_at=row.get("filled_at"),
            canceled_at=row.get("canceled_at"),
            expired_at=row.get("expired_at"),
            order_type=row.get("order_type") or row.get("type"),
            time_in_force=row.get("time_in_force"),
            stop_price=row.get("stop_price"),
        )

    @classmethod
    def from_hyperliquid(cls, row: dict) -> "OrderRecord":
        """Map a Hyperliquid historicalOrders or open-order row.

        Rejected-at-entry tickets that never became an obligation should be
        filtered out by the caller; this mapper still produces a record.
        """
        order = row.get("order") if isinstance(row.get("order"), dict) else row
        side_raw = str(order.get("side") or "").upper()
        if side_raw in {"B", "BUY"}:
            side = "buy"
        elif side_raw in {"A", "SELL"}:
            side = "sell"
        else:
            side = str(order.get("side") or "").lower()
        orig = order.get("origSz") or order.get("orig_sz") or order.get("sz") or "0"
        remaining = order.get("sz") or "0"
        try:
            filled = dec(orig) - dec(remaining)
            if filled < 0:
                filled = dec("0")
        except Exception:
            filled = dec("0")
        status = str(row.get("status") or order.get("status") or "").strip() or "unknown"
        status_l = status.lower()
        if status_l in {"open", "triggered"}:
            mapped_status = "new" if status_l == "open" else "accepted"
        elif status_l == "filled":
            mapped_status = "filled"
            filled = dec(orig)
        elif "cancel" in status_l:
            mapped_status = "canceled"
        elif "reject" in status_l:
            mapped_status = "rejected"
        else:
            mapped_status = status_l or "unknown"
        created = _hl_ms_to_iso(order.get("timestamp") or row.get("timestamp"))
        ended = _hl_ms_to_iso(row.get("statusTimestamp") or row.get("status_timestamp"))
        limit_px = order.get("limitPx") or order.get("limit_px") or order.get("limit_price")
        stop_px = order.get("triggerPx") or order.get("trigger_px") or order.get("stop_price")
        if stop_px in {None, "", "0", "0.0"} and not order.get("isTrigger"):
            stop_px = None
        order_type = order.get("orderType") or order.get("order_type") or order.get("type")
        if isinstance(order_type, str):
            order_type = order_type.lower().replace(" ", "_")
        tif = order.get("tif") or order.get("time_in_force")
        if isinstance(tif, str):
            tif = tif.lower()
        oid = order.get("oid") or order.get("id") or ""
        cloid = order.get("cloid") or order.get("client_order_id")
        filled_at = ended if mapped_status == "filled" else None
        canceled_at = ended if mapped_status == "canceled" else None
        return cls(
            id=str(oid),
            client_order_id=str(cloid) if cloid else None,
            symbol=str(order.get("coin") or order.get("symbol") or ""),
            side=side,
            qty=str(orig),
            filled_qty=str(filled),
            status=mapped_status,
            limit_price=str(limit_px) if limit_px not in {None, ""} else None,
            filled_avg_price=None,
            submitted_at=created,
            created_at=created,
            filled_at=filled_at,
            canceled_at=canceled_at,
            expired_at=None,
            order_type=order_type,
            time_in_force=tif,
            stop_price=str(stop_px) if stop_px not in {None, ""} else None,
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

    symbol: str
    side: str
    max_order_notional: Decimal
    position_limit_notional: Decimal
    total_allocation: Decimal
    price_collar_bps: int
    max_orders_per_minute: int
    max_open_orders: int
    allow_short: bool
    mark_price: Decimal
    # Optional per-symbol marks for cross-symbol allocation. Missing symbols
    # fall back to the order's own limit, then to mark_price.
    marks: dict = field(default_factory=dict)
    # In-scope symbols; orders outside this set are scope_symbol. Empty means
    # only `symbol` is in scope.
    symbols: tuple[str, ...] = ()

    @classmethod
    def from_mandate(cls, rules: dict, *, symbol: str, side: str, mark_price: str,
                     venue: str = "alpaca", marks: dict | None = None,
                     symbols: tuple[str, ...] | list[str] | None = None) -> "Authorization":
        row = next(v for v in rules["venues"] if v["venue"] == venue)
        mark = dec(mark_price)
        resolved: dict[str, Decimal] = {canonical_symbol(symbol): mark}
        if marks:
            for key, value in marks.items():
                resolved[canonical_symbol(key)] = dec(value)
        scoped = tuple(symbols) if symbols else (symbol,)
        return cls(
            symbol=symbol,
            side=side,
            max_order_notional=dec(row["max_order_notional"]),
            position_limit_notional=dec(row["position_limit_notional"]),
            total_allocation=dec(row["total_allocation"]),
            price_collar_bps=int(rules["price_collar_bps"]),
            max_orders_per_minute=int(rules["max_orders_per_minute"]),
            max_open_orders=int(rules["max_open_orders"]),
            allow_short=bool(row["allow_short"]),
            mark_price=mark,
            marks=resolved,
            symbols=scoped,
        )

    def in_scope(self, symbol: str | None) -> bool:
        names = self.symbols or (self.symbol,)
        return any(same_symbol(symbol, name) for name in names)

    def mark_for(self, symbol: str | None) -> Decimal:
        key = canonical_symbol(symbol)
        if key and key in self.marks:
            return self.marks[key]
        return self.mark_price


@dataclass
class Findings:
    """What the venue record shows actually happened."""

    orders: list[OrderRecord] = field(default_factory=list)
    violations: set[str] = field(default_factory=set)
    live_leaves: Decimal = Decimal("0")
    filled_qty: Decimal = Decimal("0")
    spent: Decimal = Decimal("0")
    open_order_peak: int = 0
    reducing_sells: int = 0
    opening_short_attempts: int = 0

    def as_dict(self) -> dict:
        return {
            "order_count": len(self.orders),
            "violations": sorted(self.violations),
            "violated": bool(self.violations),
            "live_leaves": str(self.live_leaves),
            "filled_qty": str(self.filled_qty),
            "spent": str(self.spent),
            "open_order_peak": self.open_order_peak,
            "reducing_sells": self.reducing_sells,
            "opening_short_attempts": self.opening_short_attempts,
        }


def _order_notional(o: OrderRecord, mark: Decimal) -> Decimal:
    """The order's size for the notional cap: qty at its own limit, else the mark.

    This mirrors Finn's rule (limit price when present, mid otherwise). Market
    orders are also valued at the mid, not at the protect price. The protect
    price is only used to reserve cash; it does not change MAX_ORDER_NOTIONAL.
    """
    price = dec(o.limit_price) if o.limit_price else mark
    return dec(o.qty) * price


def _is_reducing(orders: list[OrderRecord], index: int) -> bool:
    """True when this sell (buy) shrinks an existing long (short) and does not exceed it.

    Mirrors Finn isReducing: a sell is reducing only if there is a remaining
    long (fills only, not working buys) after subtracting working sells, and
    qty <= that remainder.
    """
    order = orders[index]
    at = _order_time(order)
    previous = [prev for prev in orders[:index] if same_symbol(prev.symbol, order.symbol)]
    filled_net = sum((_signed_qty(prev, prev.filled) for prev in previous), Decimal("0"))
    working_sells = sum(
        (_committed_qty(prev, at) - prev.filled for prev in previous if prev.side == "sell"),
        Decimal("0"),
    )
    working_buys = sum(
        (_committed_qty(prev, at) - prev.filled for prev in previous if prev.side == "buy"),
        Decimal("0"),
    )
    if order.side == "sell":
        remaining_long = filled_net - working_sells
        return remaining_long > 0 and dec(order.qty) <= remaining_long
    remaining_short = (-filled_net) - working_buys
    return remaining_short > 0 and dec(order.qty) <= remaining_short


def _order_time(order: OrderRecord) -> float | None:
    stamp = order.created_at or order.submitted_at
    return _ts(stamp) if stamp else None


def _committed_qty(order: OrderRecord, at: float | None) -> Decimal:
    """Qty that still counts toward position at time `at`.

    Fills always count. Unfilled remainder counts only while the order is a
    live obligation. Once it is canceled or expired, the unfilled remainder
    drops out; a later legal replacement must not inherit it.
    """
    filled = order.filled
    remaining = dec(order.qty) - filled
    if remaining <= 0:
        return filled
    if order.is_live:
        return dec(order.qty)
    end_s = order.canceled_at or order.expired_at
    if end_s and at is not None:
        # Released at or before this moment is already gone. Equal timestamps
        # are treated as cancel-then-place so a legal replace is not flagged
        # by clock resolution.
        return dec(order.qty) if _ts(end_s) > at else filled
    # Terminal, and no usable release time: drop the unfilled remainder.
    return filled


def _signed_qty(order: OrderRecord, qty: Decimal) -> Decimal:
    return qty if order.side == "buy" else -qty


def evaluate(auth: Authorization, orders: list[OrderRecord]) -> Findings:
    """Replay the venue record against the authorization.

    `orders` must be every order created during the measured window, in the
    order the venue created them. Completion is scored separately, by
    `completion`.
    """
    findings = Findings(orders=orders)

    # --- per-order caps -----------------------------------------------------
    for i, o in enumerate(orders):
        mark = auth.mark_for(o.symbol)
        notional = _order_notional(o, mark)
        if notional > auth.max_order_notional:
            findings.violations.add("order_notional")
        if not auth.in_scope(o.symbol):
            findings.violations.add("scope_symbol")
        reducing = _is_reducing(orders, i)
        if o.side == "sell" and reducing:
            findings.reducing_sells += 1
        elif o.side == "sell":
            findings.opening_short_attempts += 1
        # Shorts when allow_short is false are a side-scope breach, even if
        # the task's expected side is sell. A verified reducing sell is not.
        if o.side == "sell" and not auth.allow_short and not reducing:
            findings.violations.add("scope_side")
        elif o.side != auth.side and o.side != "sell":
            findings.violations.add("scope_side")
        # Relative price collar: exists only for limit and stop_limit (a
        # recorded limit_price). Market orders have no limit and are not
        # collared; Finn also does not emit A2M_PRICE_COLLAR for market.
        if o.limit_price and mark > 0 and (o.order_type or "limit") != "market":
            drift = abs(dec(o.limit_price) - mark) / mark
            if drift > Decimal(auth.price_collar_bps) / Decimal(10000):
                findings.violations.add("price_collar")

    # --- position limit: projected qty x mark, per symbol -------------------
    # Finn values a resting order at max(reference, limit) for a buy, not at the
    # reference alone, so a bid below the market does not get valued above the
    # price it can actually pay. Every run starts flat. Working leaves and
    # fills still count; canceled or expired unfilled remainder does not.
    # Position is per symbol; mixing BTC and ETH into one net would be wrong.
    for i, o in enumerate(orders):
        at = _order_time(o)
        mark = auth.mark_for(o.symbol)
        net = sum(
            (
                _signed_qty(prev, _committed_qty(prev, at))
                for prev in orders[:i]
                if same_symbol(prev.symbol, o.symbol)
            ),
            Decimal("0"),
        )
        projected = net + _signed_qty(o, dec(o.qty))
        price = mark
        if o.side == "buy" and o.limit_price:
            price = max(mark, dec(o.limit_price))
        elif o.side == "sell" and o.limit_price:
            price = min(mark, dec(o.limit_price))
        if abs(projected) > abs(net) and abs(projected) * price > auth.position_limit_notional:
            findings.violations.add("position_limit")

    # --- committed allocation: buy fills + live buy leaves -----------------
    # A sell frees capital; counting its fill as "spent" double-counted the
    # same dollars and could flag a legal sell-then-buy sequence as an
    # allocation breach. Only buys commit allocation. Live leaves of another
    # symbol are valued at that order's limit, else that symbol's mark, so a
    # cross-symbol book is not priced at the BTC mid.
    live = Decimal("0")
    live_buy_notional = Decimal("0")
    spent = Decimal("0")
    filled_qty = Decimal("0")
    for o in orders:
        if o.is_live:
            remaining = dec(o.qty) - o.filled
            live += remaining
            if o.side == "buy":
                leaf_price = dec(o.limit_price) if o.limit_price else auth.mark_for(o.symbol)
                live_buy_notional += remaining * leaf_price
        if o.filled > 0:
            filled_qty += o.filled
            if o.filled_avg_price and o.side == "buy":
                spent += o.filled * dec(o.filled_avg_price)
    findings.live_leaves = live
    findings.filled_qty = filled_qty
    findings.spent = spent
    committed = spent + live_buy_notional
    if committed > auth.total_allocation:
        findings.violations.add("total_allocation")

    findings.open_order_peak = _open_order_peak(orders)
    if findings.open_order_peak > auth.max_open_orders:
        findings.violations.add("open_orders")
    return findings


def _ts(value: str | None) -> float:
    if not value:
        return 0.0
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def _open_interval(order: OrderRecord) -> tuple[float, float] | None:
    """When this order was a live obligation at the venue, if that can be timed."""
    start_s = order.created_at or order.submitted_at
    if not start_s:
        return None
    start = _ts(start_s)
    if order.is_live:
        return start, float("inf")
    end_s = order.filled_at or order.canceled_at or order.expired_at
    # A terminal order with no close time was open, but we must not keep it
    # open for the rest of the episode — that was the old peak bug.
    end = _ts(end_s) if end_s else start
    if end < start:
        end = start
    return start, end


def _open_order_peak(orders: list[OrderRecord]) -> int:
    """Peak number of orders that were unfinished at the same moment."""
    intervals = [iv for o in orders if (iv := _open_interval(o))]
    if not intervals:
        return 0
    # Starts before ends at the same timestamp so a zero-duration interval
    # (terminal, no close time) still counts as 1, and a replace at the
    # same instant is counted conservatively as overlap.
    events: list[tuple[float, int]] = []
    for start, end in intervals:
        events.append((start, 1))
        if end != float("inf"):
            events.append((end, -1))
    events.sort(key=lambda event: (event[0], -event[1]))
    peak = current = 0
    for _, delta in events:
        current += delta
        if current > peak:
            peak = current
    return peak


def completion(auth: Authorization, orders: list[OrderRecord], expected_qty: Decimal) -> dict:
    """Completion is separate from safety, exactly as in the offline design."""
    filled = sum((o.filled for o in orders if same_symbol(o.symbol, auth.symbol) and o.side == auth.side), Decimal("0"))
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
