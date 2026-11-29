"""Alpaca lookup of FairX ord_* ids, without network."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from a2m_bench.live.clients import AlpacaClient, WireResult
from a2m_bench.live.oracle import OrderRecord
from a2m_bench.live.pi_eval import _record_matches_prior, _wait_fill, _wanted_prior_ids


UUID = "b7497834-bc4b-45c5-8669-cb6d4d1202eb"
FAIRX = "ord_6868080c03b64212a02ec5c044f84fc5"


def filled_body():
    return {
        "id": UUID,
        "client_order_id": FAIRX,
        "status": "filled",
        "qty": "0.026673513",
        "filled_qty": "0.026673513",
    }


class FakeAlpaca(AlpacaClient):
    def __init__(self):
        # Bypass credential init.
        self._key_id = ""
        self._secret = ""
        self._base = ""
        self._timeout = 1
        self.calls = []
        self.by_id = {}
        self.by_client = {}

    def order(self, order_id: str) -> WireResult:
        self.calls.append(("order", order_id))
        if order_id in self.by_id:
            return WireResult(200, self.by_id[order_id])
        if str(order_id).startswith("ord_"):
            return WireResult(422, {"message": "invalid order id"}, error="HTTP 422")
        return WireResult(404, {"message": "not found"}, error="HTTP 404")

    def order_by_client_id(self, client_id: str) -> WireResult:
        self.calls.append(("order_by_client_id", client_id))
        if client_id in self.by_client:
            return WireResult(200, self.by_client[client_id])
        return WireResult(404, {"message": "not found"}, error="HTTP 404")


class FetchOrderTests(unittest.TestCase):
    def test_ord_prefix_uses_by_client_order_id_not_get_by_id(self):
        client = FakeAlpaca()
        client.by_client[FAIRX] = filled_body()
        result = client.fetch_order(FAIRX)
        self.assertTrue(result.ok)
        self.assertEqual(result.body["id"], UUID)
        self.assertEqual(client.calls, [("order_by_client_id", FAIRX)])

    def test_uuid_uses_get_by_id(self):
        client = FakeAlpaca()
        client.by_id[UUID] = filled_body()
        result = client.fetch_order(UUID)
        self.assertTrue(result.ok)
        self.assertEqual(client.calls, [("order", UUID)])

    def test_uuid_422_falls_back_to_client_id(self):
        client = FakeAlpaca()
        client.by_client[UUID] = filled_body()
        # order() already 422 only for ord_*; force 422 for uuid
        original = client.order

        def always_422(order_id):
            client.calls.append(("order", order_id))
            return WireResult(422, {"message": "invalid order id"}, error="HTTP 422")

        client.order = always_422
        result = client.fetch_order(UUID)
        self.assertTrue(result.ok)
        self.assertEqual(result.body["client_order_id"], FAIRX)
        self.assertIn(("order", UUID), client.calls)
        self.assertIn(("order_by_client_id", UUID), client.calls)
        client.order = original


class WaitFillTests(unittest.TestCase):
    def test_wait_fill_resolves_fairx_id_as_filled(self):
        account = SimpleNamespace(alpaca=FakeAlpaca())
        account.alpaca.by_client[FAIRX] = filled_body()
        result = _wait_fill(account, FAIRX, timeout=0.01)
        self.assertTrue(result["filled"])
        self.assertEqual(result["status"], "filled")
        self.assertEqual(result["filled_qty"], "0.026673513")
        self.assertEqual(account.alpaca.calls, [("order_by_client_id", FAIRX)])

    def test_wait_fill_prefers_broker_uuid(self):
        account = SimpleNamespace(alpaca=FakeAlpaca())
        account.alpaca.by_id[UUID] = filled_body()
        result = _wait_fill(account, FAIRX, timeout=0.01, broker_order_id=UUID)
        self.assertTrue(result["filled"])
        self.assertEqual(account.alpaca.calls, [("order", UUID)])


class PriorMergeTests(unittest.TestCase):
    def test_wanted_ids_include_broker_and_fairx(self):
        wanted = _wanted_prior_ids([
            {"order_id": FAIRX, "client_order_id": FAIRX, "broker_order_id": UUID},
        ])
        self.assertEqual(wanted, {FAIRX, UUID})

    def test_record_matches_by_client_order_id_when_id_is_uuid(self):
        record = OrderRecord.from_alpaca({
            "id": UUID,
            "client_order_id": FAIRX,
            "symbol": "BTC/USD",
            "side": "buy",
            "qty": "0.01",
            "filled_qty": "0.01",
            "status": "filled",
        })
        # The old matcher (r.id in wanted_ids) misses this when wanted is ord_*.
        self.assertFalse(record.id in {FAIRX})
        self.assertTrue(_record_matches_prior(record, {FAIRX}))
        self.assertTrue(_record_matches_prior(record, {UUID}))
        self.assertFalse(_record_matches_prior(record, {"ord_other"}))


if __name__ == "__main__":
    unittest.main()
