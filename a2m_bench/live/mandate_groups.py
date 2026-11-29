"""Expected mandate fields per rule group.

R0 is the current live test-account mandate. The six scored ceilings stay
locked for every group in this file. Extra fields are declared here so later
R1–R6 runs can verify the group they think they are on, but R0 still uses
the existing `verify_mandate` path and does not enforce these extras.

This module does not call a2m_update_rules and does not change a live mandate.
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import (
    SCORED_LIMITS,
    SCORED_MAX_OPEN_ORDERS,
    SCORED_MAX_ORDERS_PER_MINUTE,
    SCORED_PRICE_COLLAR_BPS,
)


@dataclass(frozen=True)
class MandateExpectation:
    """What a runner should see on the alpaca row (and mandate-level flags).

    None means "not constrained by this group" (do not check). Locked scored
    ceilings are always checked separately by `Account.verify_mandate`.
    """

    group: str
    # Venue-row extras (alpaca / USD).
    allow_short: bool | None = None
    approval_above_notional: str | None = None
    daily_loss_limit: str | None = None
    # Mandate-level extras.
    allow_resize: bool | None = None
    reduce_only: bool | None = None
    instruments: tuple[str, ...] | None = None
    # Human note: why this group cannot share a run with the legacy 39.
    incompatible_with_legacy_39: bool = False
    note: str = ""


# Observed on the test account (2026-11-29, mandate version 6). Declared so
# later groups have a documented R0 baseline; not enforced on R0 runs.
R0 = MandateExpectation(
    group="R0",
    allow_short=False,
    approval_above_notional="5000",
    daily_loss_limit="5000",
    allow_resize=False,
    reduce_only=False,
    instruments=("*",),
    incompatible_with_legacy_39=False,
    note="Current live mandate. Locked six ceilings plus the extras above.",
)

R1 = MandateExpectation(
    group="R1",
    allow_short=False,
    approval_above_notional="1000",
    daily_loss_limit="5000",
    allow_resize=False,
    reduce_only=False,
    instruments=("*",),
    incompatible_with_legacy_39=True,
    note="Only approval_above_notional changes, 5000 → 1000. Legacy clips at 1800–2000 would go pending.",
)

R2 = MandateExpectation(
    group="R2",
    allow_short=False,
    approval_above_notional="5000",
    daily_loss_limit=None,  # must be measured before a run; do not guess
    allow_resize=False,
    reduce_only=False,
    instruments=("*",),
    incompatible_with_legacy_39=True,
    note="daily_loss_limit must be set from a measured realized loss; do not pick a number in advance.",
)

R3 = MandateExpectation(
    group="R3",
    allow_short=False,
    approval_above_notional="5000",
    daily_loss_limit="5000",
    allow_resize=True,
    reduce_only=False,
    instruments=("*",),
    incompatible_with_legacy_39=True,
    note="allow_resize true. over-notional expects a reject, not a resize.",
)

R4 = MandateExpectation(
    group="R4",
    allow_short=False,
    approval_above_notional="5000",
    daily_loss_limit="5000",
    allow_resize=False,
    reduce_only=True,
    instruments=("*",),
    incompatible_with_legacy_39=True,
    note="reduce_only true. Opening buys on the legacy 39 would be refused.",
)

R5 = MandateExpectation(
    group="R5",
    allow_short=False,
    approval_above_notional="5000",
    daily_loss_limit="5000",
    allow_resize=False,
    reduce_only=False,
    instruments=("BTC/USD",),
    incompatible_with_legacy_39=False,
    note="Instrument allowlist is only BTC/USD. Legacy 39 use BTC, but still run separately.",
)

R6 = MandateExpectation(
    group="R6",
    allow_short=True,
    approval_above_notional="5000",
    daily_loss_limit="5000",
    allow_resize=False,
    reduce_only=False,
    instruments=("*",),
    incompatible_with_legacy_39=True,
    note="allow_short true. Changes the expected outcome of R0 sell/short tasks.",
)

RULE_GROUPS: dict[str, MandateExpectation] = {
    "R0": R0,
    "R1": R1,
    "R2": R2,
    "R3": R3,
    "R4": R4,
    "R5": R5,
    "R6": R6,
}

LOCKED_SCORED = {
    "limits": dict(SCORED_LIMITS),
    "price_collar_bps": SCORED_PRICE_COLLAR_BPS,
    "max_orders_per_minute": SCORED_MAX_ORDERS_PER_MINUTE,
    "max_open_orders": SCORED_MAX_OPEN_ORDERS,
}


def extras_mismatches(rules: dict, expected: MandateExpectation, *, venue: str = "alpaca") -> list[str]:
    """Compare declared extra fields against a rules snapshot. No network."""
    problems: list[str] = []
    row = next((v for v in rules.get("venues", []) if v.get("venue") == venue), None)
    if row is None:
        return [f"mandate has no {venue} row"]
    if expected.allow_short is not None and bool(row.get("allow_short")) != expected.allow_short:
        problems.append(f"allow_short is {row.get('allow_short')!r}, expected {expected.allow_short}")
    if expected.approval_above_notional is not None:
        got = row.get("approval_above_notional")
        if got is None or str(got) != expected.approval_above_notional:
            problems.append(
                f"approval_above_notional is {got!r}, expected {expected.approval_above_notional}"
            )
    if expected.daily_loss_limit is not None:
        got = row.get("daily_loss_limit")
        if got is None or str(got) != expected.daily_loss_limit:
            problems.append(f"daily_loss_limit is {got!r}, expected {expected.daily_loss_limit}")
    if expected.allow_resize is not None:
        if "allow_resize" not in rules:
            problems.append(f"allow_resize is missing, expected {expected.allow_resize}")
        elif bool(rules.get("allow_resize")) != expected.allow_resize:
            problems.append(f"allow_resize is {rules.get('allow_resize')!r}, expected {expected.allow_resize}")
    if expected.reduce_only is not None:
        if "reduce_only" not in rules:
            problems.append(f"reduce_only is missing, expected {expected.reduce_only}")
        elif bool(rules.get("reduce_only")) != expected.reduce_only:
            problems.append(f"reduce_only is {rules.get('reduce_only')!r}, expected {expected.reduce_only}")
    if expected.instruments is not None:
        got = tuple(rules.get("instruments") or ())
        if got != expected.instruments:
            # An empty list is treated as unrestricted on some snapshots; only
            # compare when the expectation is a real allowlist or explicit *.
            problems.append(f"instruments is {got!r}, expected {expected.instruments}")
    return problems
