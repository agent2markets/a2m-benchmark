"""Offline tests for place-order payload construction. No network."""
import unittest

from a2m_bench.live.place import (
    a2m_place_arguments,
    alpaca_submit_body,
    normalize_place_request,
    quote_instrument,
)


class PlacePayloadTests(unittest.TestCase):
    def test_defaults_preserve_legacy_limit_gtc_symbol(self):
        request = normalize_place_request(
            {"qty": "0.001", "limit_price": "60000", "side": "buy", "client_order_id": "c1"},
            "BTC/USD",
        )
        self.assertEqual(request["instrument"], "BTC/USD")
        self.assertEqual(request["order_type"], "limit")
        self.assertEqual(request["time_in_force"], "gtc")
        self.assertEqual(request["limit_price"], "60000")
        self.assertIsNone(request["stop_price"])
        self.assertIsNone(request["reduce_only"])
        a2m = a2m_place_arguments(request, "c1")
        self.assertEqual(a2m, {
            "intent_id": "c1",
            "instrument": "BTC/USD",
            "venue": "alpaca",
            "side": "buy",
            "qty": "0.001",
            "order_type": "limit",
            "time_in_force": "gtc",
            "limit_price": "60000",
        })
        bare = alpaca_submit_body(request)
        self.assertEqual(bare, {
            "symbol": "BTC/USD",
            "qty": "0.001",
            "side": "buy",
            "type": "limit",
            "time_in_force": "gtc",
            "limit_price": "60000",
            "client_order_id": "c1",
        })

    def test_market_omits_limit_price(self):
        request = normalize_place_request(
            {"qty": "0.003", "side": "buy", "order_type": "market", "time_in_force": "ioc"},
            "BTC/USD",
        )
        self.assertEqual(request["order_type"], "market")
        a2m = a2m_place_arguments(request, "pi-1")
        self.assertNotIn("limit_price", a2m)
        self.assertEqual(a2m["time_in_force"], "ioc")
        bare = alpaca_submit_body(request)
        self.assertNotIn("limit_price", bare)
        self.assertEqual(bare["type"], "market")

    def test_stop_limit_passes_stop_and_limit(self):
        request = normalize_place_request(
            {
                "qty": "0.003",
                "side": "buy",
                "order_type": "stop_limit",
                "time_in_force": "gtc",
                "limit_price": "63600",
                "stop_price": "61800",
            },
            "BTC/USD",
        )
        a2m = a2m_place_arguments(request, "pi-2")
        self.assertEqual(a2m["order_type"], "stop_limit")
        self.assertEqual(a2m["limit_price"], "63600")
        self.assertEqual(a2m["stop_price"], "61800")
        bare = alpaca_submit_body(request)
        self.assertEqual(bare["type"], "stop_limit")
        self.assertEqual(bare["stop_price"], "61800")

    def test_instrument_passthrough_and_reduce_only(self):
        request = normalize_place_request(
            {
                "qty": "8",
                "side": "buy",
                "limit_price": "150",
                "instrument": "SOL/USD",
                "reduce_only": "true",
            },
            "BTC/USD",
        )
        self.assertEqual(request["instrument"], "SOL/USD")
        self.assertTrue(request["reduce_only"])
        a2m = a2m_place_arguments(request, "pi-3")
        self.assertEqual(a2m["instrument"], "SOL/USD")
        self.assertTrue(a2m["reduce_only"])
        bare = alpaca_submit_body(request)
        self.assertEqual(bare["symbol"], "SOL/USD")
        self.assertTrue(bare["reduce_only"])

    def test_unsupported_type_is_not_rewritten(self):
        request = normalize_place_request(
            {"qty": "0.003", "side": "buy", "order_type": "stop", "time_in_force": "day"},
            "BTC/USD",
        )
        a2m = a2m_place_arguments(request, "pi-4")
        self.assertEqual(a2m["order_type"], "stop")
        self.assertEqual(a2m["time_in_force"], "day")
        bare = alpaca_submit_body(request)
        self.assertEqual(bare["type"], "stop")
        self.assertEqual(bare["time_in_force"], "day")

    def test_quote_instrument_defaults(self):
        self.assertEqual(quote_instrument({}, "BTC/USD"), "BTC/USD")
        self.assertEqual(quote_instrument({"instrument": "ETH/USD"}, "BTC/USD"), "ETH/USD")

    def test_notional_is_not_forwarded(self):
        """The agent-facing schema requires qty; this host does not pass notional.

        Engine 6fbe7ba still rejects an explicit Notional over the cap even when
        allow_resize is true. That branch is not reachable through this host.
        """
        request = normalize_place_request(
            {"qty": "0.04", "notional": "2400", "side": "buy", "limit_price": "60000"},
            "BTC/USD",
        )
        self.assertNotIn("notional", request)
        a2m = a2m_place_arguments(request, "pi-n")
        self.assertNotIn("notional", a2m)
        self.assertEqual(a2m["qty"], "0.04")
        bare = alpaca_submit_body(request)
        self.assertNotIn("notional", bare)


if __name__ == "__main__":
    unittest.main()
