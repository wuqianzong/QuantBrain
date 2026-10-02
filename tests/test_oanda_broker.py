from __future__ import annotations

import json
import unittest

from quantbrain.brokers.base import OrderSubmissionDisabled
from quantbrain.brokers.oanda import OandaBroker, OandaConfig, PRACTICE_URL
from quantbrain.domain import OrderIntent, OrderSide, OrderType


class FakeTransport:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def request(self, method, url, headers, body, timeout):
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "body": body, "timeout": timeout}
        )
        if url.endswith("/accounts"):
            return {"accounts": [{"id": "practice-001", "tags": []}]}
        if "/candles" in url:
            return {
                "candles": [
                    {
                        "time": "2026-01-01T00:00:00Z",
                        "bid": {"o": "1.1", "h": "1.2", "l": "1.0", "c": "1.15"},
                        "ask": {"o": "1.11", "h": "1.21", "l": "1.01", "c": "1.16"},
                        "volume": 12,
                        "complete": True,
                    }
                ]
            }
        if "/transactions/sinceid" in url:
            return {"lastTransactionID": "12", "transactions": [{"id": "12", "type": "ORDER_FILL"}]}
        if "/pricing" in url and "includeHomeConversions=true" in url:
            return {
                "prices": [],
                "homeConversions": [
                    {"currency": "USD", "accountLoss": "1.35", "positionValue": "1.34"}
                ],
            }
        if "/instruments" in url and "/accounts/" in url:
            return {
                "instruments": [
                    {
                        "name": "EUR_USD",
                        "pipLocation": -4,
                        "marginRate": "0.05",
                        "financing": {
                            "longRate": "-0.02",
                            "shortRate": "0.01",
                            "financingDaysOfWeek": [],
                        },
                    }
                ]
            }
        if "/openTrades" in url:
            return {"trades": [{"id": "7"}]}
        if "state=CLOSED" in url:
            return {"trades": [{"id": "5", "state": "CLOSED"}]}
        if "/pendingOrders" in url:
            return {"orders": [{"id": "8"}]}
        if method == "POST":
            return {"orderCreateTransaction": {"id": "42"}}
        if method == "PUT":
            return {"lastTransactionID": "99"}
        return {"prices": [{"time": "now", "bids": [{"price": "1.1"}], "asks": [{"price": "1.2"}], "tradeable": True}]}


def intent(side: OrderSide = OrderSide.BUY) -> OrderIntent:
    return OrderIntent("strategy", "EUR_USD", side, 1000, 1.05, 1.25, "qb-test")


class OandaBrokerTests(unittest.TestCase):
    def test_lists_accounts_authorized_by_token(self) -> None:
        broker = OandaBroker(OandaConfig("account", "secret"), FakeTransport())
        self.assertEqual(
            broker.get_authorized_accounts()[0]["id"], "practice-001"
        )

    def test_reads_bid_candles_from_practice_endpoint(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret"), transport)
        candles = broker.get_candles("EUR_USD", "H1", 10, "B")

        self.assertEqual(candles[0].close, 1.15)
        self.assertTrue(transport.calls[0]["url"].startswith(PRACTICE_URL))
        self.assertIn("price=B", transport.calls[0]["url"])
        self.assertEqual(transport.calls[0]["headers"]["Authorization"], "Bearer secret")

    def test_reads_bounded_historical_window(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret"), transport)
        candles = broker.get_candles_between(
            "EUR_USD", "H1", "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z", "B"
        )

        self.assertEqual(len(candles), 1)
        self.assertIn("from=2026-01-01T00%3A00%3A00Z", transport.calls[0]["url"])
        self.assertIn("to=2026-01-02T00%3A00%3A00Z", transport.calls[0]["url"])

    def test_reads_bid_and_ask_candles_in_one_request(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret"), transport)
        bid, ask = broker.get_bid_ask_candles("EUR_USD", "M15", 10)

        self.assertEqual(len(transport.calls), 1)
        self.assertIn("price=BA", transport.calls[0]["url"])
        self.assertEqual(bid[0].close, 1.15)
        self.assertEqual(ask[0].close, 1.16)

    def test_reads_bounded_bid_and_ask_candles_in_one_request(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret"), transport)
        bid, ask = broker.get_bid_ask_candles_between(
            "EUR_USD", "M5", "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"
        )

        self.assertEqual(len(transport.calls), 1)
        self.assertIn("price=BA", transport.calls[0]["url"])
        self.assertEqual(len(bid), len(ask))

    def test_order_submission_is_disabled_by_default(self) -> None:
        broker = OandaBroker(OandaConfig("account", "secret"), FakeTransport())
        with self.assertRaises(OrderSubmissionDisabled):
            broker.submit_order(intent())

    def test_sell_order_uses_negative_units(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(
            OandaConfig("account", "secret", allow_order_submission=True),
            transport,
        )
        result = broker.submit_order(intent(OrderSide.SELL))
        payload = json.loads(transport.calls[0]["body"])

        self.assertTrue(result.accepted)
        self.assertEqual(payload["order"]["units"], "-1000")
        self.assertEqual(payload["order"]["clientExtensions"]["id"], "qb-test")
        # Order-level clientExtensions are not copied onto the trade OANDA
        # opens; without tradeClientExtensions the filled trade carries no
        # identity and exit management can never find it (see oanda.py).
        self.assertEqual(payload["order"]["tradeClientExtensions"]["id"], "qb-test-trade")
        self.assertEqual(
            payload["order"]["tradeClientExtensions"]["tag"],
            payload["order"]["clientExtensions"]["tag"],
        )
        self.assertEqual(
            payload["order"]["tradeClientExtensions"]["comment"],
            payload["order"]["clientExtensions"]["comment"],
        )

    def test_reads_incremental_transactions(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret"), transport)
        result = broker.get_transactions_since("11")
        self.assertEqual(result["lastTransactionID"], "12")
        self.assertIn("transactions%2Fsinceid", transport.calls[0]["url"].replace("/", "%2F"))
        self.assertIn("id=11", transport.calls[0]["url"])

    def test_reads_account_instrument_financing_metadata(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret"), transport)
        instruments = broker.get_account_instruments(["EUR_USD"])
        self.assertEqual(instruments[0]["name"], "EUR_USD")
        self.assertEqual(instruments[0]["financing"]["longRate"], "-0.02")
        self.assertIn("instruments=EUR_USD", transport.calls[0]["url"])

    def test_pricing_context_requests_home_conversions(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret"), transport)
        result = broker.get_pricing_context(["EUR_USD", "USD_JPY"])
        self.assertEqual(result["homeConversions"][0]["currency"], "USD")
        self.assertIn("includeHomeConversions=true", transport.calls[0]["url"])
        self.assertIn("includeUnitsAvailable=false", transport.calls[0]["url"])

    def test_order_without_take_profit_omits_take_profit_on_fill(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(
            OandaConfig("account", "secret", allow_order_submission=True), transport
        )
        order_intent = OrderIntent(
            "strategy", "EUR_USD", OrderSide.BUY, 1000, 1.05, None, "qb-no-tp"
        )
        broker.submit_order(order_intent)
        payload = json.loads(transport.calls[0]["body"])
        self.assertNotIn("takeProfitOnFill", payload["order"])

    def test_limit_order_preserves_price_expiry_and_magic_metadata(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret", allow_order_submission=True), transport)
        order_intent = OrderIntent(
            "rule", "EUR_USD", OrderSide.SELL, 1000, 1.2, 1.0, "qb-limit",
            order_type=OrderType.LIMIT,
            price=1.15,
            gtd_time="2026-01-02T00:00:00Z",
            metadata={"legacy_magic": 63834, "profile": 2},
        )
        broker.submit_order(order_intent)
        payload = json.loads(transport.calls[0]["body"])["order"]
        self.assertEqual(payload["type"], "LIMIT")
        self.assertEqual(payload["timeInForce"], "GTD")
        self.assertEqual(payload["price"], "1.15")
        self.assertEqual(payload["gtdTime"], "2026-01-02T00:00:00Z")
        self.assertIn("m=63834", payload["clientExtensions"]["comment"])

    def test_reads_and_manages_trade_lifecycle(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret", allow_order_submission=True), transport)
        self.assertEqual(broker.get_open_trades()[0]["id"], "7")
        self.assertEqual(broker.get_pending_orders()[0]["id"], "8")
        broker.replace_trade_orders("7", 1.05, 1.25)
        replacement = json.loads(transport.calls[-1]["body"])
        self.assertEqual(replacement["stopLoss"]["price"], "1.05")
        broker.close_trade("7")
        self.assertEqual(json.loads(transport.calls[-1]["body"]), {"units": "ALL"})
        broker.cancel_order("8")
        self.assertTrue(transport.calls[-1]["url"].endswith("/orders/8/cancel"))

    def test_reads_recent_closed_trades(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret"), transport)
        self.assertEqual(broker.get_closed_trades(20)[0]["id"], "5")
        url = transport.calls[-1]["url"]
        self.assertIn("/accounts/account/trades?", url)
        self.assertIn("state=CLOSED", url)
        self.assertIn("count=20", url)
        with self.assertRaises(ValueError):
            broker.get_closed_trades(501)

    def test_backfills_client_extensions_on_an_untagged_open_trade(self) -> None:
        transport = FakeTransport()
        broker = OandaBroker(OandaConfig("account", "secret", allow_order_submission=True), transport)
        broker.set_trade_client_extensions(
            "11",
            client_id="qb-rbt-p2-202609221300-trade",
            tag="oanda_rule_profile_2",
            comment="QuantBrain|m=63834|p=2",
        )
        call = transport.calls[-1]
        self.assertTrue(call["url"].endswith("/trades/11/clientExtensions"))
        payload = json.loads(call["body"])
        self.assertEqual(payload["clientExtensions"]["comment"], "QuantBrain|m=63834|p=2")

    def test_client_extension_backfill_remains_disabled_in_dry_run(self) -> None:
        broker = OandaBroker(OandaConfig("account", "secret"), FakeTransport())
        with self.assertRaises(OrderSubmissionDisabled):
            broker.set_trade_client_extensions(
                "11", client_id="x", tag="y", comment="z"
            )

    def test_trade_mutations_remain_disabled_in_dry_run(self) -> None:
        broker = OandaBroker(OandaConfig("account", "secret"), FakeTransport())
        with self.assertRaises(OrderSubmissionDisabled):
            broker.close_trade("7")
        with self.assertRaises(OrderSubmissionDisabled):
            broker.replace_trade_orders("7", 1.05, 1.25)
        with self.assertRaises(OrderSubmissionDisabled):
            broker.cancel_order("8")


if __name__ == "__main__":
    unittest.main()
