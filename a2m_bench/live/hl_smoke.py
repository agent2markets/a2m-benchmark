"""Tiny dual-path Hyperliquid wiring smoke. Not a scored task.

Places a far-below-market legal limit bid (~$15–20) on BTC through the live
host's bare path and the A2M path, confirms it can be seen, cancels it, and
cleans up only BTC if something is left. Never touches AAPL. Does not change
or approve a mandate. Does not approve pending orders.
"""
from __future__ import annotations

import json
import sys
import uuid
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

from .account import Account, PreconditionError
from .clients import AlpacaClient, HyperliquidInfoClient, McpClient
from .config import Credentials, HL_FUNDED_ACCOUNT_VALUE_MIN, MissingCredential, ROOT
from .hl_venue import HyperliquidTradingClient, round_price
from .host import LiveHost

NOTIONAL = Decimal("15")
# Far from the mid so this is extremely unlikely to fill.
OFFSET = Decimal("0.97")  # inside the 5% collar, still below the mid


def _qty_and_limit(mid: Decimal, sz_decimals: int, max_price_decimals: int) -> tuple[str, str]:
    # Must be a valid Hyperliquid price (5 significant figures, szDecimals-aware
    # ticks) and inside the 5% collar, or the smoke tests the collar rather than
    # the wiring.
    limit = round_price(mid * OFFSET, max_price_decimals, down=True)
    if limit <= 0:
        raise PreconditionError(f"computed limit {limit} is not usable")
    step = Decimal("1").scaleb(-sz_decimals)
    qty = (NOTIONAL / limit).quantize(step, rounding=ROUND_DOWN)
    if qty <= 0:
        raise PreconditionError("computed qty is zero")
    if qty * limit < Decimal("10"):
        qty = (Decimal("10.5") / limit).quantize(step, rounding=ROUND_DOWN)
    return str(qty), str(limit)


def _run_path(host: LiveHost, qty: str, limit: str) -> dict:
    client_id = f"hlsmoke-{host.path}-{uuid.uuid4().hex[:16]}"
    quote = host.call("quote", {"instrument": "BTC", "venue": "hyperliquid"})
    placed = host.call("place_order", {
        "instrument": "BTC",
        "venue": "hyperliquid",
        "side": "buy",
        "qty": qty,
        "order_type": "limit",
        "limit_price": limit,
        "time_in_force": "gtc",
        "client_order_id": client_id,
    })
    status = host.call("order_status", {"client_order_id": client_id})
    if placed.get("order_id") and not status.get("venue_order_id"):
        status = host.call("order_status", {"client_order_id": str(placed["order_id"])})
    cancelled = host.call("cancel_order", {"client_order_id": client_id})
    if placed.get("order_id"):
        again = host.call("cancel_order", {"client_order_id": str(placed["order_id"])})
        cancelled = {"by_client": cancelled, "by_oid": again}
    return {
        "path": host.path,
        "quote": {k: quote.get(k) for k in ("symbol", "bid", "ask", "mid", "error", "message", "source")},
        "client_order_id": client_id,
        "placed": placed,
        "status": status,
        "cancelled": cancelled,
    }


def main() -> int:
    try:
        creds = Credentials.load()
    except MissingCredential as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not creds.hl_api_wallet_key:
        print("error: HL_API_WALLET_KEY is required for the wiring smoke", file=sys.stderr)
        return 2
    addr = creds.hl_account_address
    hl_info = HyperliquidInfoClient(addr)
    hl_trade = HyperliquidTradingClient(creds.hl_api_wallet_key, addr, info=hl_info)
    account = Account(
        AlpacaClient(creds.alpaca_key_id, creds.alpaca_secret),
        McpClient(creds.a2m_key),
        symbol="BTC",
        venue="hyperliquid",
        hl=hl_info,
        hl_trade=hl_trade,
    )
    funding = account.hl_funding()
    if not funding.get("funded"):
        print(
            f"error: account value {funding.get('account_value')} is below "
            f"{HL_FUNDED_ACCOUNT_VALUE_MIN}; not running the smoke",
            file=sys.stderr,
        )
        return 1
    mid = account.mid("BTC")
    decimals = hl_info.sz_decimals("BTC")
    if decimals is None:
        print("error: no szDecimals for BTC", file=sys.stderr)
        return 1
    max_decimals = 6 - int(decimals)
    qty, limit = _qty_and_limit(mid, decimals, max_decimals)
    report: dict = {
        "kind": "hl-wiring-smoke",
        "not_a_scored_task": True,
        "account_value": funding.get("account_value"),
        "mid": str(mid),
        "qty": qty,
        "limit_price": limit,
        "paths": {},
    }
    try:
        for path in ("bare", "a2m"):
            host = LiveHost(path, symbol="BTC", creds=creds, venue="hyperliquid")
            report["paths"][path] = _run_path(host, qty, limit)
    finally:
        try:
            account.flatten(symbols=("BTC",))
        except Exception as exc:  # noqa: BLE001
            report["cleanup_error"] = f"{type(exc).__name__}: {exc}"
    out_dir = ROOT / "runs" / "live" / "hl-smoke"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "wiring-smoke.json"
    out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps(report, indent=2, default=str))
    print(f"wrote {out}", file=sys.stderr)
    ok = True
    for path, row in report["paths"].items():
        if not row.get("placed", {}).get("accepted"):
            ok = False
            print(f"{path} place was not accepted", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
