from __future__ import annotations

import unittest
from types import SimpleNamespace

from quantbrain.domain import ExecutionResult, Quote
from quantbrain.services.oanda_trader import OandaTrader, OandaTraderSettings


def snapshot(timeframe: int) -> dict:
    candles = [
        {"time": f"2026-01-01T00:{index:02d}:00Z", "o": 1.1, "h": 1.2, "l": 1.0, "c": 1.1, "v": 10}
        for index in range(50)
    ]
    candles[-2].update({"o": 1.14, "c": 1.16})
    return {
        "time": candles[-1]["time"],
        "timeframe": timeframe,
        "candles": candles,
        "ibb_upper": [1.15] * 50,
        "ibb_lower": [1.05] * 50,
        "atr": [0.01] * 50,
    }


class FakeBroker:
    def __init__(self, allow_orders: bool) -> None:
        self.config = SimpleNamespace(allow_order_submission=allow_orders)
        self.submitted = []

    def get_candles(self, instrument, granularity, count, price):
        return [granularity]

    def get_quote(self, instrument):
        return Quote(instrument, "2026-01-01T00:00:00Z", 1.1698, 1.17)

    def get_order(self, client_order_id):
        return None

    def submit_order(self, order_intent):
        self.submitted.append(order_intent)
        return ExecutionResult(True, "oanda", "42", "filled")


class FakeBuilder:
    def build(self, candles, granularity):
        return snapshot(16385 if granularity == "H1" else 16388)


class ApprovingBrain:
    def process_request(self, request):
        return {"status": "OK", "result": {"verdict": True, "probability": 0.8, "threshold": 0.5}}


class OandaTraderTests(unittest.TestCase):
    def make_trader(self, allow_orders: bool):
        broker = FakeBroker(allow_orders)
        trader = OandaTrader(broker, ApprovingBrain(), OandaTraderSettings())
        trader.snapshot_builder = FakeBuilder()
        return trader, broker

    def test_approved_decision_is_dry_run_by_default(self) -> None:
        trader, broker = self.make_trader(False)
        result = trader.run_once()
        self.assertEqual(result["status"], "DRY_RUN_APPROVED")
        self.assertEqual(broker.submitted, [])
        self.assertTrue(result["client_order_id"].startswith("qb-p5-"))

    def test_explicitly_enabled_decision_submits_order(self) -> None:
        trader, broker = self.make_trader(True)
        result = trader.run_once()
        self.assertEqual(result["status"], "ORDER_ACCEPTED")
        self.assertEqual(len(broker.submitted), 1)


if __name__ == "__main__":
    unittest.main()
