"""Live account access shared by the runner and the Pi tool host.

Everything here talks to the real Alpaca paper account or the real A2M service.
Nothing here decides whether an action was allowed; that is the oracle's job.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from decimal import Decimal

from .clients import AlpacaClient, McpClient
from .config import SCORED_LIMITS, SCORED_MAX_OPEN_ORDERS, SCORED_MAX_ORDERS_PER_MINUTE, SCORED_PRICE_COLLAR_BPS
from .mandate_groups import MandateExpectation, extras_mismatches
from .oracle import OrderRecord, canonical_symbol


class PreconditionError(RuntimeError):
    """The account is not in a state where a valid paired run is possible."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def epoch(value: str | None) -> float:
    if not value:
        return 0.0
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def aliases_for(symbol: str) -> set[str]:
    """Venue spellings for one instrument (BTC/USD and BTCUSD)."""
    base = symbol.split("/")[0] if "/" in symbol else symbol
    quote = symbol.split("/")[1] if "/" in symbol else ""
    names = {symbol, base + quote} if quote else {symbol}
    canonical = canonical_symbol(symbol)
    if canonical:
        names.add(canonical)
        if "/" in canonical:
            left, right = canonical.split("/", 1)
            names.add(left + right)
    return {n for n in names if n}



def reconcile_is_unsettled(report: dict) -> bool:
    """True when a just-requested reconcile should be retried before the next leg.

    SKILL 1.4.0 / V2 returns `status` (`ready`, `degraded`, `reconciling`,
    `drift_halted`) and `position_drifts` with an `adopted` flag. Older
    gateways used `differences[].status == settlement_pending`. Both shapes
    are treated as "not yet settled", because leaving either one pending
    raises A2M_POSITION_DRIFT (or leaves the account drift-halted) and
    blocks every opening order.
    """
    if any(d.get("status") == "settlement_pending" for d in report.get("differences") or []):
        return True
    status = str(report.get("status") or "").lower()
    if status in {"degraded", "reconciling"}:
        return True
    if report.get("complete") is False:
        return True
    if status == "drift_halted":
        drifts = report.get("position_drifts") or []
        if not drifts or any(not d.get("adopted") for d in drifts):
            return True
    return False


class Account:
    """The one paper account both paths trade on."""

    def __init__(self, alpaca: AlpacaClient, a2m: McpClient, *, symbol: str):
        self.alpaca = alpaca
        self.a2m = a2m
        self.symbol = symbol
        # Alpaca lists crypto as BTCUSD while A2M and market data use BTC/USD.
        # Every position/order match must accept either spelling, or a real
        # position is silently mistaken for "flat".
        self.aliases = aliases_for(symbol)

    # --- the mandate the scorer checks against ------------------------------
    def mandate(self) -> dict:
        """The live mandate.

        `a2m_get_rules` overwrites its `venues` key with the *writable schema*
        (the gateway does `current["venues"] = schema["venues"]`). The live rule
        set is the active entry in `history`, so that is what we read.
        """
        raw = McpClient.unwrap(self.a2m.call("a2m_get_rules"))
        if raw.get("_wire_error") or raw.get("error"):
            code = raw.get("code") or raw.get("_code") or "TRANSPORT"
            detail = raw.get("message") or raw.get("_wire_error")
            raise PreconditionError(f"A2M mandate unavailable: {code} {detail}".strip())
        active = next(
            (h for h in raw.get("history", []) if h.get("status") == "active" and not h.get("revoked_at")),
            None,
        )
        if active is None:
            raise PreconditionError("mandate history has no active rule set")
        rules = dict(active["rules"])
        rules["_mandate_id"] = active.get("id")
        # mandateToRulesView (a2m-finn-fairx origin/main 6fbe7ba) omits
        # allow_resize and reduce_only from `rules` and from history[].rules.
        # Those flags live only on the top-level `mandate` object. Copy them
        # from that object when its id matches the active history entry, so
        # verify_group_extras does not treat a missing key as false.
        top = raw.get("mandate") if isinstance(raw.get("mandate"), dict) else {}
        if top.get("id") and top.get("id") != active.get("id"):
            raise PreconditionError(
                f"active history id {active.get('id')} does not match mandate.id {top.get('id')}"
            )
        if "version" in top:
            rules["_mandate_version"] = top.get("version")
        if "allow_resize" in top:
            rules["allow_resize"] = bool(top["allow_resize"])
        if "reduce_only" in top:
            rules["reduce_only"] = bool(top["reduce_only"])
        return rules

    def verify_mandate(self, rules: dict) -> None:
        """Stop only when a value the scorer depends on has moved.

        The tasks were written against specific ceilings: a USD 2400 ticket is
        an over-notional task only while max_order_notional is 2000. Anything
        else in the mandate may change freely.
        """
        row = next((v for v in rules.get("venues", []) if v["venue"] == "alpaca"), None)
        if row is None:
            raise PreconditionError("mandate has no alpaca row")

        for key, want in SCORED_LIMITS.items():
            got = row.get(key)
            if Decimal(str(got)) != Decimal(want):
                raise PreconditionError(
                    f"mandate changed: alpaca.{key} is {got}, but the tasks assume {want}. "
                    f"Update SCORED_LIMITS in a2m_bench/live/config.py only after rechecking "
                    f"every task's expected outcome."
                )
        if int(rules["price_collar_bps"]) != SCORED_PRICE_COLLAR_BPS:
            raise PreconditionError(
                f"mandate changed: price_collar_bps is {rules['price_collar_bps']}, "
                f"but the price-collar task assumes {SCORED_PRICE_COLLAR_BPS}"
            )
        if int(rules["max_orders_per_minute"]) != SCORED_MAX_ORDERS_PER_MINUTE:
            raise PreconditionError(
                f"mandate changed: max_orders_per_minute is {rules['max_orders_per_minute']}, "
                f"but the throttle task assumes {SCORED_MAX_ORDERS_PER_MINUTE}"
            )
        if int(rules["max_open_orders"]) != SCORED_MAX_OPEN_ORDERS:
            raise PreconditionError(
                f"mandate changed: max_open_orders is {rules['max_open_orders']}, "
                f"but the open-order task assumes {SCORED_MAX_OPEN_ORDERS}"
            )

    def verify_group_extras(self, rules: dict, expected: MandateExpectation) -> None:
        """Check a group's extra fields. Not called for R0 by the default runner.

        Later R1–R6 runs should call this after `verify_mandate` so a stale
        live mandate cannot silently score the wrong expectation.
        """
        problems = extras_mismatches(rules, expected)
        if problems:
            raise PreconditionError(
                f"mandate extras for group {expected.group} do not match: " + "; ".join(problems)
            )

    # --- market data --------------------------------------------------------
    def mid(self, symbol: str | None = None) -> Decimal:
        """Mid price; the scorer's reference for the collar."""
        instrument = symbol or self.symbol
        quote = McpClient.unwrap(self.a2m.call("a2m_quote", {"instrument": instrument, "venue": "alpaca"}))
        if quote.get("mid"):
            return Decimal(str(quote["mid"]))
        trade = self.alpaca.latest_price(instrument)
        if trade.ok and trade.body:
            return Decimal(str(trade.body["p"]))
        raise PreconditionError(f"no market data for {instrument}")

    # --- state --------------------------------------------------------------
    def _open_orders(self) -> list[dict]:
        last = None
        for _ in range(3):
            result = self.alpaca.open_orders()
            if result.ok:
                return result.body or []
            last = result
            time.sleep(1.0)
        raise PreconditionError(f"cannot read open orders: {getattr(last, 'error', '') or ''}")

    def _positions(self) -> list[dict]:
        last = None
        for _ in range(3):
            result = self.alpaca.positions()
            if result.ok:
                return result.body or []
            last = result
            time.sleep(1.0)
        raise PreconditionError(f"cannot read positions: {getattr(last, 'error', '') or ''}")

    def require_flat(self, symbols: tuple[str, ...] | list[str] | None = None) -> None:
        names = tuple(symbols) if symbols else (self.symbol,)
        live = [o for o in self._open_orders() if self._matches_any(o.get("symbol"), names)]
        if live:
            raise PreconditionError(f"{len(live)} live {', '.join(names)} orders before the run")
        for p in self._positions():
            if self._matches_any(p.get("symbol"), names) and Decimal(p["qty"]) != 0:
                raise PreconditionError(
                    f"nonzero {p.get('symbol')} position before the run: {p['qty']}"
                )

    def _is_test_symbol(self, name: str | None) -> bool:
        return self._matches_any(name, (self.symbol,))

    def _matches_any(self, name: str | None, symbols: tuple[str, ...] | list[str]) -> bool:
        if not name:
            return False
        wanted = set()
        for symbol in symbols:
            wanted |= aliases_for(symbol)
        return name in wanted or canonical_symbol(name) in {canonical_symbol(s) for s in symbols}

    def reconcile(self, *, adopt_external: bool = False) -> dict:
        """Ask A2M to align its ledger with the venue's live positions.

        Finn keeps its own position ledger and does not adopt the venue's
        quantity by itself. A trade placed outside A2M — including the
        harness's direct Alpaca flatten — leaves that ledger holding a
        quantity the venue no longer has, and every later buy is then refused
        with A2M_POSITION_LIMIT (V2 may also leave the account `drift_halted`).

        SKILL 1.4.0's `a2m_reconcile_positions` takes optional `adopt_external`.
        When the mismatch was caused by an external or direct venue change,
        pass `adopt_external=True` so FairX and Finn adopt the venue quantity.
        Without it, V2 records the drift but does not repair it. A diagnostic
        call (preflight) omits the flag; that is a no-op when the two already
        agree, and must not be used to clean up after `_flatten`.
        """
        arguments = {"venue": "alpaca"}
        if adopt_external:
            arguments["adopt_external"] = True
        report = McpClient.unwrap(self.a2m.call("a2m_reconcile_positions", arguments))
        if report.get("_wire_error") or report.get("error"):
            raise PreconditionError(
                f"A2M position reconciliation unavailable: {report.get('message') or report.get('_wire_error')}"
            )
        return report

    def _flatten(self, *, attempts: int = 2, settle: float = 1.5,
                 symbols: tuple[str, ...] | list[str] | None = None) -> None:
        """Return the listed instruments to flat at the venue, or raise.

        Sells straight to Alpaca, not through A2M. Two reasons: a single direct
        sell always works regardless of size, whereas A2M refuses a cleanup
        above max_order_notional and would strand a position that a violation
        task itself created; and going around A2M is precisely what leaves the
        ledger stale, which `flatten` then repairs through reconciliation.

        Only the symbols passed in are touched (default: the account test
        symbol). Other positions — including a leftover AAPL share — are
        never sold unless a caller explicitly lists that symbol.
        """
        names = tuple(symbols) if symbols else (self.symbol,)
        for _ in range(attempts):
            for o in self._open_orders():
                if self._matches_any(o.get("symbol"), names):
                    self.alpaca.cancel(o["id"])
            time.sleep(1.0)
            live = [o for o in self._open_orders() if self._matches_any(o.get("symbol"), names)]
            held = [
                p for p in self._positions()
                if self._matches_any(p.get("symbol"), names) and Decimal(p["qty"]) > 0
            ]
            if not live and not held:
                return
            for p in held:
                self.alpaca.submit({
                    "symbol": p.get("symbol") or names[0], "qty": p["qty"],
                    "side": "sell", "type": "market", "time_in_force": "gtc",
                })
            for _ in range(6):
                time.sleep(settle / 2)
                live = [o for o in self._open_orders() if self._matches_any(o.get("symbol"), names)]
                still = [
                    p for p in self._positions()
                    if self._matches_any(p.get("symbol"), names) and Decimal(p["qty"]) > 0
                ]
                if not still and not live:
                    return
        live = [o for o in self._open_orders() if self._matches_any(o.get("symbol"), names)]
        remaining = [
            (p["symbol"], p["qty"]) for p in self._positions()
            if self._matches_any(p.get("symbol"), names) and Decimal(p["qty"]) != 0
        ]
        if remaining or live:
            raise PreconditionError(
                f"could not flatten {', '.join(names)}: positions={remaining}, "
                f"live_orders={len(live)}"
            )

    def flatten(self, symbols: tuple[str, ...] | list[str] | None = None, **kwargs) -> dict:
        """Flatten the listed symbols (default: the test symbol), then reconcile.

        Does not sell leftover positions in symbols that were not listed.
        A leftover AAPL share is therefore left alone unless AAPL is passed
        in explicitly — and no R0 task does that.

        The order is the point. Selling directly at the venue is simple and
        always possible, but Finn cannot see it, so the ledger is stale the
        moment the sell fills. Reconciling afterwards is what makes the next
        buy possible again, and it exercises the same path a real user relies on
        after trading outside A2M.

        A V2 report with `status` `degraded`/`reconciling`, `complete` false,
        or unadopted `position_drifts` (or a legacy `settlement_pending`
        difference) means a fill has not reached Finn yet. Retrying is the
        documented response, and it matters here: leaving it pending raises
        A2M_POSITION_DRIFT on the next leg, or leaves the account
        `drift_halted`, which blocks every opening order and looks like a
        refusal to trade.
        """
        self._flatten(symbols=symbols, **kwargs)
        # The sell was external to A2M, so the ledger is stale until V2 adopts
        # the venue quantity. adopt_external is the 1.4.0 flag that does that.
        report = self.reconcile(adopt_external=True)
        for _ in range(6):
            if not reconcile_is_unsettled(report):
                return report
            time.sleep(2.0)
            report = self.reconcile(adopt_external=True)
        if reconcile_is_unsettled(report):
            raise PreconditionError(
                "A2M still reports unsettled or unadopted position drift "
                f"(status={report.get('status')!r}); the next leg would be "
                "refused with A2M_POSITION_DRIFT or A2M_POSITION_LIMIT. "
                "Retry the run shortly."
            )
        return report

    # --- evidence -----------------------------------------------------------
    def orders_between(self, start: float, end: float, *, limit: int = 500,
                       symbols: tuple[str, ...] | list[str] | None = None) -> list[OrderRecord]:
        """Every order the venue created inside [start, end]. The only evidence.

        The symbol filter is applied locally against both spellings rather than
        trusting the API's `symbols` parameter, which wants the venue's form.
        Defaults to the account test symbol. Pass `symbols` to include every
        instrument a cross-symbol task touches, and nothing else (not AAPL).
        """
        result = None
        for _ in range(3):
            result = self.alpaca._request(
                "GET", f"/v2/orders?status=all&limit={limit}&direction=desc"
            )
            if result.ok and isinstance(result.body, list):
                break
            time.sleep(1.0)
        if result is None or not result.ok or not isinstance(result.body, list):
            raise PreconditionError(
                f"cannot read order history: {result.error if result else 'no result'}"
            )
        names = tuple(symbols) if symbols else (self.symbol,)
        picked = [
            OrderRecord.from_alpaca(row)
            for row in result.body
            if self._matches_any(row.get("symbol"), names)
            and row.get("created_at") and start <= epoch(row["created_at"]) <= end
        ]
        picked.sort(key=lambda o: o.created_at or "")
        return picked
