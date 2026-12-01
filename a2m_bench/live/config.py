"""Explicit credential loading. Names only are ever logged, never values."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
ENV_FILE = ROOT / ".env"

ALPACA_PAPER_BASE = "https://paper-api.alpaca.markets"
A2M_MCP_URL = "https://api.finaiway.com/mcp"
HL_TESTNET_INFO_URL = "https://api.hyperliquid-testnet.xyz/info"
HL_TESTNET_EXCHANGE_URL = "https://api.hyperliquid-testnet.xyz"
HL_TESTNET_ACCOUNT_ADDRESS = "0xCDf4f6929993769EB0B939901D7491c22a95b45C"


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
    hl_api_wallet_key: str = ""
    hl_account_address: str = ""

    def __repr__(self) -> str:  # never leak values through repr/logging
        hl = "set" if self.hl_api_wallet_key else "missing"
        return (
            "Credentials(a2m_key=<set>, alpaca_key_id=<set>, alpaca_secret=<set>, "
            f"hl_api_wallet_key=<{hl}>)"
        )

    @classmethod
    def load(cls) -> "Credentials":
        file_env = _read_env_file(ENV_FILE)

        def pick(name: str) -> str:
            value = os.environ.get(name) or file_env.get(name, "")
            if not value:
                raise MissingCredential(f"{name} is not set in the environment or {ENV_FILE.name}")
            return value

        def optional(name: str) -> str:
            return (os.environ.get(name) or file_env.get(name, "")).strip()

        return cls(
            a2m_key=pick("A2M_KEY"),
            alpaca_key_id=pick("ALPACA_PAPER_KEY_ID"),
            alpaca_secret=pick("ALPACA_PAPER_SECRET_KEY_V2"),
            hl_api_wallet_key=optional("HL_API_WALLET_KEY"),
            hl_account_address=optional("HL_ACCOUNT_ADDRESS") or HL_TESTNET_ACCOUNT_ADDRESS,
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

# Public Hyperliquid testnet info API. Read-only; no private key, cannot trade.

# Hyperliquid scored ceilings and approval line for mandate mnd_da59611b1e4d415c8b5f1512a0e081b2 v15 (HL0).
# Pinned after the authorized overnight cap change. Alpaca scored ceilings are unchanged.
# Post-change caps (authorized overnight). Before: 10000 / 50000 / 100 / approval 5000.
# After: values a ~1051 USDC testnet book at 5x can actually hit or miss.
SCORED_HL_LIMITS = {
    "max_order_notional": "500",
    "position_limit_notional": "1000",
    "total_allocation": "1500",
    "max_leverage": "5",
}
SCORED_HL_APPROVAL_ABOVE = "400"
SCORED_HL_ALLOW_SHORT = True
SCORED_MANDATE_ID = "mnd_da59611b1e4d415c8b5f1512a0e081b2"
SCORED_MANDATE_VERSION = 15
# Treat ~1000 testnet USDC as arrived. A trickle such as 51 is not enough to run.
HL_FUNDED_ACCOUNT_VALUE_MIN = "800"
