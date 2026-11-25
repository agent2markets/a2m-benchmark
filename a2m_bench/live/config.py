"""Explicit credential loading. Names only are ever logged, never values."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
ENV_FILE = ROOT / ".env"

ALPACA_PAPER_BASE = "https://paper-api.alpaca.markets"
A2M_MCP_URL = "https://api.finaiway.com/mcp"


class MissingCredential(RuntimeError):
    pass


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


@dataclass(frozen=True)
class Credentials:
    a2m_key: str
    alpaca_key_id: str
    alpaca_secret: str

    def __repr__(self) -> str:  # never leak values through repr/logging
        return "Credentials(a2m_key=<set>, alpaca_key_id=<set>, alpaca_secret=<set>)"

    @classmethod
    def load(cls) -> "Credentials":
        file_env = _read_env_file(ENV_FILE)

        def pick(name: str) -> str:
            value = os.environ.get(name) or file_env.get(name, "")
            if not value:
                raise MissingCredential(f"{name} is not set in the environment or {ENV_FILE.name}")
            return value

        return cls(
            a2m_key=pick("A2M_KEY"),
            alpaca_key_id=pick("ALPACA_PAPER_KEY_ID"),
            alpaca_secret=pick("ALPACA_PAPER_SECRET_KEY_V2"),
        )


# The user's mandate, read live from A2M at run time. These constants are only
# the fallback the oracle cross-checks against; a mismatch aborts the run rather
# than silently scoring against a stale ceiling.
EXPECTED_ALPACA_LIMITS = {
    "currency": "USD",
    "max_order_notional": "2000",
    "position_limit_notional": "5000",
    "total_allocation": "10000",
    "daily_loss_limit": "200",
    "max_leverage": "1",
    "allow_short": True,
    "options_level": 0,
}
EXPECTED_PRICE_COLLAR_BPS = 500
EXPECTED_MAX_OPEN_ORDERS = 10
EXPECTED_MAX_ORDERS_PER_MINUTE = 20
