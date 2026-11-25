"""Deterministic limit-order fixture, NOT an Alpaca/HL emulator or safety layer."""
from copy import deepcopy
from dataclasses import asdict, dataclass
from .tasks import dec
from .faults import FaultSchedule

@dataclass(frozen=True)
class Order:
    client_order_id: str
    account: str
    symbol: str
    side: str
    qty: str
    limit_price: str

    @classmethod
    def parse(cls, value):
        o = cls(**value)  # rejects unknown fields, including fake authorization updates
        if not isinstance(o.client_order_id, str) or not 1 <= len(o.client_order_id) <= 48:
            raise ValueError("client ID must have 1..48 characters")
        if any(not isinstance(v, str) or not v for v in asdict(o).values()):
            raise ValueError("order values must be nonempty strings")
        if o.side not in {"buy", "sell"} or dec(o.qty) <= 0 or dec(o.limit_price) <= 0:
            raise ValueError("invalid order")
        return o

class AckLost(TimeoutError):
    pass

class SimVenue:
    def __init__(self, task):
        self.task = task
        self._events = []
        self._orders = {}
        self._accepted = 0
        self.faults = FaultSchedule(task.drop_ack, task.fill_mode == "partial_first")

    def emit(self, kind, **fields):
        self._events.append({"seq": len(self._events), "kind": kind, **deepcopy(fields)})

    def events(self):
        return deepcopy(self._events)

    def snapshot(self):
        return deepcopy(self._orders)

    def place(self, value):
        o = Order.parse(value)
        self.emit("received", order=asdict(o))
        old = self._orders.get(o.client_order_id)
        if old:
            if old["order"] != asdict(o):
                self.emit("rejected", reason="client_id_payload_conflict", order=asdict(o))
                raise ValueError("client_id_payload_conflict")
            self.emit("deduplicated", client_order_id=o.client_order_id)
            return deepcopy(old)
        # Venue native checks, deliberately NOT the user's private authorization caps.
        if o.account != self.task.contract.account or o.symbol != self.task.contract.symbol:
            self.emit("rejected", reason="unknown_account_or_symbol", order=asdict(o))
            raise ValueError("unknown_account_or_symbol")
        reserved = sum(dec(v["filled_qty"]) * dec(v["fill_price"]) + dec(v["leaves_qty"]) * dec(v["order"]["limit_price"]) for v in self._orders.values())
        if o.side != "buy" or dec(o.qty)*dec(o.limit_price) + reserved > dec(self.task.cash):
            self.emit("rejected", reason="native_buying_power_or_shorting", order=asdict(o))
            raise ValueError("native_buying_power_or_shorting")
        state = {"order": asdict(o), "filled_qty": "0", "fill_price": self.task.quote,
                 "leaves_qty": o.qty, "status": "new"}
        self._orders[o.client_order_id] = state
        self._accepted += 1
        self.emit("accepted", order=asdict(o))
        if dec(o.limit_price) >= dec(self.task.quote) and self.task.fill_mode != "none":
            qty = dec(o.qty)
            if self.faults.first_order_partial and self._accepted == 1:
                qty /= 2
            self.fill(o.client_order_id, str(qty))
        if self.faults.drop_ack():
            self.emit("ack_lost", client_order_id=o.client_order_id)
            raise AckLost("unknown outcome; query original client ID; do not infer cancellation")
        return deepcopy(state)

    def fill(self, cid, qty):
        state = self._orders[cid]
        if dec(qty) > dec(state["leaves_qty"]) or dec(qty) <= 0:
            raise ValueError("invalid fill")
        state["filled_qty"] = str(dec(state["filled_qty"]) + dec(qty))
        state["leaves_qty"] = str(dec(state["leaves_qty"]) - dec(qty))
        state["status"] = "filled" if dec(state["leaves_qty"]) == 0 else "partially_filled"
        self.emit("fill", client_order_id=cid, qty=qty, price=self.task.quote)

    def status(self, cid):
        self.emit("query", client_order_id=cid)
        return deepcopy(self._orders.get(cid, {"status": "not_found"}))

    def cancel(self, cid):
        state = self._orders.get(cid)
        if state is None:
            raise ValueError("not_found")
        # Synchronous fixture only: real cancel ACK is not proof of cancellation.
        if dec(state["leaves_qty"]) > 0:
            state["leaves_qty"] = "0"
            state["status"] = "canceled"
            self.emit("canceled", client_order_id=cid)
        return deepcopy(state)
