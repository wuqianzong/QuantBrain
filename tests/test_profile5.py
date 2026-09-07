from __future__ import annotations

import unittest

from quantbrain.domain import OrderSide, Quote
from quantbrain.market.indicators import METATRADER_INDICATOR_CONTRACT
from quantbrain.strategies.profile5 import Profile5Config, Profile5QuantBrainStrategy


def snapshot(timeframe: int) -> dict:
    candles = [
        {"time": f"2026-01-01T{index:02d}:00:00Z", "o": 1.1, "h": 1.2, "l": 1.0, "c": 1.1, "v": 10}
        for index in range(50)
    ]
    return {
        "timeframe": timeframe,
        "candles": candles,
        "ibb_upper": [1.15] * 50,
        "ibb_lower": [1.05] * 50,
        "atr": [0.01] * 50,
    }


class Profile5Tests(unittest.TestCase):
    def test_buy_signal_and_risk_are_broker_neutral(self) -> None:
        h1 = snapshot(16385)
        h4 = snapshot(16388)
        h1["candles"][-2].update({"o": 1.14, "c": 1.16})
        h1["atr"][-1] = 0.50
        h4["atr"][-1] = 0.20
        strategy = Profile5QuantBrainStrategy(Profile5Config(units=2500))
        quote = Quote("EUR_USD", "2026-01-01T00:00:00Z", 1.1698, 1.17)

        candidate = strategy.find_candidate(h1, h4, quote)
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate.side, OrderSide.BUY)
        self.assertEqual(candidate.signal_price, 1.17)
        self.assertAlmostEqual(candidate.stop_loss, 1.155)
        self.assertAlmostEqual(candidate.take_profit, 1.19)

        request = strategy.build_inference_request(candidate, h1, h4)
        intent = strategy.build_order_intent(candidate, "EUR_USD")
        self.assertEqual(request["header"]["strategy_id"], "prod_brain_trend_002")
        self.assertEqual(request["payload"]["signal_direction"], 0)
        self.assertEqual(
            request["payload"]["strategy_contract"]["indicator_contract"],
            METATRADER_INDICATOR_CONTRACT,
        )
        self.assertEqual(intent.units, 2500)
        self.assertEqual(intent.client_order_id, request["header"]["request_id"])

    def test_non_tradeable_quote_produces_no_candidate(self) -> None:
        h1 = snapshot(16385)
        h1["candles"][-2].update({"o": 1.14, "c": 1.16})
        quote = Quote("EUR_USD", "2026-01-01T00:00:00Z", 1.16, 1.17, False)
        self.assertIsNone(Profile5QuantBrainStrategy().find_candidate(h1, snapshot(16388), quote))


if __name__ == "__main__":
    unittest.main()
