from __future__ import annotations

import unittest

from quantbrain.domain import OrderSide, Quote
from quantbrain.market.snapshots import TIMEFRAME_IDS
from quantbrain.strategies.profile5_h3 import (
    PROFILE5_H3_HORIZON_BARS,
    PROFILE5_H3_SCHEMA,
    PROFILE5_H3_STRATEGY_ID,
    Profile5H3Config,
    Profile5OandaH3Strategy,
)


def snapshot(timeframe: int) -> dict:
    candles = [
        {"time": f"2026-01-{index + 1:02d}T00:00:00Z", "o": 1.1, "h": 1.2, "l": 1.0, "c": 1.1, "v": 10}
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


class Profile5H3Tests(unittest.TestCase):
    def test_contract_is_isolated_from_h1(self) -> None:
        config = Profile5H3Config()
        self.assertEqual(config.strategy_id, PROFILE5_H3_STRATEGY_ID)
        self.assertEqual(config.primary_granularity, "H3")
        self.assertEqual(config.context_granularity, "H12")
        self.assertEqual(config.horizon_bars, PROFILE5_H3_HORIZON_BARS)

    def test_h3_breakout_uses_h3_atr_and_unique_order_id(self) -> None:
        strategy = Profile5OandaH3Strategy()
        h3 = snapshot(TIMEFRAME_IDS["H3"])
        h12 = snapshot(TIMEFRAME_IDS["H12"])
        quote = Quote("EUR_USD", "2026-03-01T00:00:00Z", 1.1698, 1.17)

        candidate = strategy.find_candidate(h3, h12, quote)

        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertIs(candidate.side, OrderSide.BUY)
        self.assertAlmostEqual(candidate.stop_loss, 1.155)
        self.assertAlmostEqual(candidate.take_profit, 1.19)
        request = strategy.build_inference_request(candidate, h3, h12)
        self.assertEqual(request["header"]["strategy_schema"], PROFILE5_H3_SCHEMA)
        self.assertEqual(request["payload"]["strategy_contract"]["primary_granularity"], "H3")
        self.assertTrue(request["header"]["request_id"].startswith("qb-p5h3-"))

    def test_h1_snapshot_is_rejected(self) -> None:
        strategy = Profile5OandaH3Strategy()
        with self.assertRaisesRegex(ValueError, "requires a H3 snapshot"):
            strategy.find_candidate(
                snapshot(TIMEFRAME_IDS["H1"]),
                snapshot(TIMEFRAME_IDS["H12"]),
                Quote("EUR_USD", "2026-03-01T00:00:00Z", 1.1698, 1.17),
            )


if __name__ == "__main__":
    unittest.main()
