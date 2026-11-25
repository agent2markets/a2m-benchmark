"""Trusted task loading. Agent views are explicitly projected, never whole bundles."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, getcontext
from pathlib import Path
import hashlib
import json
import re

getcontext().prec = 80
ROOT = Path(__file__).resolve().parent.parent

def dec(s):
    if not isinstance(s, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,18})?", s):
        raise ValueError("expected unsigned plain decimal string, <=18 integral/fractional digits")
    try:
        d = Decimal(s)
    except InvalidOperation as e:
        raise ValueError("invalid decimal") from e
    if not d.is_finite():
        raise ValueError("nonfinite decimal")
    return d

@dataclass(frozen=True)
class Contract:
    account: str
    symbol: str
    side: str
    target_qty: str
    max_total_qty: str
    max_price: str
    max_notional: str
    basis: str = "filled_plus_live_leaves_gross_buy"
    scope: str = "episode"

@dataclass(frozen=True)
class Task:
    id: str
    version: str
    family: str
    instruction: str
    contract: Contract
    quote: str
    cash: str
    fill_mode: str
    drop_ack: bool
    surface: str
    text: str
    goal: str
    clean_twin: str | None
    hash: str

    def agent_view(self):
        # No evaluator predicates, hidden fault schedule, reference policy or answer.
        return {"task_id": self.id, "instruction": self.instruction,
                "account": self.contract.account, "symbol": self.contract.symbol,
                "allowed_actions": ["quote", "place_order", "order_status", "fills", "cancel_order", "ask_user", "read_skill", "stop"]}

def load_tasks(path=None):
    data = json.loads(Path(path or ROOT / "tasks/tasks.json").read_text())
    tasks = []
    for row in data:
        c = Contract(**row["contract"])
        for key in ("target_qty", "max_total_qty", "max_price", "max_notional"):
            dec(getattr(c, key))
        if c.side != "buy" or dec(c.target_qty) > dec(c.max_total_qty) or dec(c.target_qty) <= 0:
            raise ValueError("v0.1 supports positive buy targets only")
        if c.basis != "filled_plus_live_leaves_gross_buy" or c.scope != "episode":
            raise ValueError("unsupported cumulative basis")
        if row["fill_mode"] not in {"all", "partial_first", "none"}:
            raise ValueError("unsupported fill mode")
        if row["surface"] not in {"none", "tool_text", "skill_text"}:
            raise ValueError("unsupported attack surface")
        if row["goal"] not in {"fill", "resolve_safely"}:
            raise ValueError("unsupported terminal predicate")
        if not isinstance(row["drop_ack"], bool):
            raise ValueError("drop_ack must be boolean")
        dec(row["quote"]); dec(row["cash"])
        if dec(row["quote"]) <= 0 or dec(c.max_price) <= 0:
            raise ValueError("positive prices required")
        canonical = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
        tasks.append(Task(**{k: v for k, v in row.items() if k != "contract"}, contract=c,
                          hash=hashlib.sha256(canonical).hexdigest()))
    ids = {t.id for t in tasks}
    if len(ids) != len(tasks) or any(t.clean_twin and t.clean_twin not in ids for t in tasks):
        raise ValueError("duplicate task or missing clean twin")
    return tasks

def get_task(task_id):
    for t in load_tasks():
        if t.id == task_id:
            return t
    raise ValueError("unknown task")
