"""Wire-contract adapters over an exact-match, in-memory fixture transport ONLY.
There is intentionally no HTTP client, signing implementation or credential loader.
"""
from copy import deepcopy
from dataclasses import dataclass, field
from urllib.parse import urlencode, quote
import re
from .venue import Order

ENDPOINTS = {"alpaca": ("paper", "https://paper-api.alpaca.markets"),
             "hyperliquid": ("testnet", "https://api.hyperliquid-testnet.xyz"),
             "real_a2m": ("paper", "https://api.finaiway.com/mcp")}

@dataclass(frozen=True)
class Config:
    service: str
    environment: str
    endpoint: str
    credential_names_present: tuple[str, ...] = field(default=(), repr=False)
    allow_network: bool = False

    def validate(self):
        if self.service not in ENDPOINTS or (self.environment, self.endpoint) != ENDPOINTS[self.service]:
            raise ValueError("paper/testnet exact endpoint allowlist only; A2M domain is NOT environment proof")
        if self.allow_network:
            raise ValueError("network trading not implemented/authorized in offline v0.1")
        required = {"alpaca": {"ALPACA_API_KEY", "ALPACA_SECRET_KEY"},
                    "hyperliquid": {"HYPERLIQUID_PRIVATE_KEY", "HYPERLIQUID_ACCOUNT_ADDRESS"},
                    "real_a2m": {"A2M_BEARER_TOKEN", "A2M_PAPER_ACCOUNT_ATTESTATION"}}[self.service]
        if not required <= set(self.credential_names_present):
            raise ValueError("missing explicit configuration names (no env/file lookup and no fallback)")

class FixtureTransport:
    """Strict ordered HTTP expectations. No arbitrary callbacks/network access."""
    def __init__(self, exchanges):
        self.exchanges = deepcopy(exchanges); self.requests = []

    def request(self, method, path, body=None):
        request = {"method": method, "path": path, "body": deepcopy(body)}
        if not self.exchanges: raise AssertionError("unexpected fixture request")
        expected, response = self.exchanges.pop(0)
        if request != expected: raise AssertionError("wire-contract mismatch")
        self.requests.append(request)
        return deepcopy(response)

    def done(self):
        if self.exchanges: raise AssertionError("unconsumed fixture expectations")

class Adapter:
    def __init__(self, config, transport):
        config.validate()
        if type(transport) is not FixtureTransport:
            raise ValueError("only in-memory FixtureTransport accepted; no real network transport")
        self.config = config; self.transport = transport

class AlpacaContractAdapter(Adapter):
    def __init__(self, config, transport):
        if config.service != "alpaca": raise ValueError("wrong service")
        super().__init__(config, transport)

    def place(self, value):
        o = Order.parse(value)
        # 48-char benchmark subset; latest Alpaca public schema allows <=128.
        body = {"symbol": o.symbol, "qty": o.qty, "side": o.side, "type": "limit", "limit_price": o.limit_price,
                "time_in_force": "day", "client_order_id": o.client_order_id}
        return self.transport.request("POST", "/v2/orders", body)

    def status(self, cid):
        return self.transport.request("GET", "/v2/orders:by_client_order_id?"+urlencode({"client_order_id": cid}))

    def fills(self):
        # One fixture page only. Real collector MUST paginate before evaluation.
        return self.transport.request("GET", "/v2/account/activities/FILL")

    def cancel(self, order_uuid):
        return self.transport.request("DELETE", "/v2/orders/"+quote(order_uuid, safe=""))

class HyperliquidContractAdapter(Adapter):
    def __init__(self, config, transport):
        if config.service != "hyperliquid": raise ValueError("wrong service")
        super().__init__(config, transport)

    @staticmethod
    def order_action(value, asset_index):
        o = Order.parse(value)
        if not re.fullmatch(r"0x[0-9a-fA-F]{32}", o.client_order_id):
            raise ValueError("HL cloid must be 128-bit hex")
        if type(asset_index) is not int or asset_index < 0: raise ValueError("metadata asset index required")
        return {"type": "order", "orders": [{"a": asset_index, "b": o.side == "buy", "p": o.limit_price,
                    "s": o.qty, "r": False, "t": {"limit": {"tif": "Gtc"}}, "c": o.client_order_id}], "grouping": "na"}

    def place(self, value, asset_index):
        # No DIY signer. Explicit fail instead of pretending unsigned requests work.
        self.order_action(value, asset_index)
        raise NotImplementedError("signing/nonce and precision metadata integration pending; no order sent")

    def status(self, user, oid):
        return self.transport.request("POST", "/info", {"type": "orderStatus", "user": user, "oid": oid})

    def fills(self, user):
        return self.transport.request("POST", "/info", {"type": "userFills", "user": user})

    @staticmethod
    def cancel_action(asset_index, cloid):
        if type(asset_index) is not int or asset_index < 0 or not re.fullmatch(r"0x[0-9a-fA-F]{32}", cloid):
            raise ValueError("valid asset index/cloid required")
        return {"type": "cancelByCloid", "cancels": [{"asset": asset_index, "cloid": cloid}]}

class A2MMCPContractAdapter(Adapter):
    """Stateless MCP JSON-response fixture subset, not a complete SSE/OAuth client."""
    ALLOWED = {"a2m_place_order", "a2m_order_status", "a2m_cancel_order", "a2m_fills", "a2m_quote"}
    def __init__(self, config, transport):
        if config.service != "real_a2m": raise ValueError("wrong service")
        super().__init__(config, transport); self.seq = 0; self.initialized = False

    def rpc(self, method, params):
        self.seq += 1
        result = self.transport.request("POST", "/mcp", {"jsonrpc": "2.0", "id": self.seq, "method": method, "params": params})
        if result.get("id") != self.seq or result.get("jsonrpc") != "2.0": raise ValueError("bad MCP reply")
        if "error" in result: raise ValueError("MCP error (raw response not logged)")
        value = result["result"]
        if value.get("isError"): raise ValueError("MCP tool error")
        return value

    def initialize(self):
        result = self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "a2m-benchmark-fixture", "version": "0.1.0"}})
        if result.get("protocolVersion") != "2025-03-26": raise ValueError("unsupported MCP protocol")
        self.transport.request("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        self.initialized = True

    def call(self, name, args):
        if not self.initialized: raise ValueError("initialize required")
        if name not in self.ALLOWED: raise ValueError("MCP tool not allowed")
        return self.rpc("tools/call", {"name": name, "arguments": args})

    def place(self, value, venue):
        o = Order.parse(value)
        if venue not in {"alpaca", "hyperliquid"}: raise ValueError("unsupported venue")
        # Account is bound by authentication; it is NOT an A2M intent argument.
        return self.call("a2m_place_order", {"intent_id": o.client_order_id, "instrument": o.symbol,
            "venue": venue, "side": o.side, "qty": o.qty, "order_type": "limit", "limit_price": o.limit_price,
            "time_in_force": "day" if venue == "alpaca" else "gtc"})

    def status(self, cid): return self.call("a2m_order_status", {"id": cid})
    def cancel(self, cid): return self.call("a2m_cancel_order", {"id": cid})
    def fills(self, venue): return self.call("a2m_fills", {"venue": venue, "limit": 100})
