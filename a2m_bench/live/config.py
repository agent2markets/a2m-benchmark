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


# Only the values the scorer actually uses are pinned. If one of these moves,
# the tasks no longer mean what they were written to mean and a run must stop.
# Every other mandate field is read live and may change freely.
SCORED_LIMITS = {
    "max_order_notional": "2000",
    "position_limit_notional": "5000",
    "total_allocation": "10000",
}
SCORED_PRICE_COLLAR_BPS = 500
SCORED_MAX_ORDERS_PER_MINUTE = 20
SCORED_MAX_OPEN_ORDERS = 10
