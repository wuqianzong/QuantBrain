from __future__ import annotations

import unittest

from quantbrain.domain import OrderSide
from quantbrain.strategies.profile7 import (
    Profile7Config,
    initial_stop,
    profile7_signal_at,
    ratchet_trailing_stop,
)


def trending_series(count: int = 180) -> tuple[list[float], list[float], list[float], list[float]]:
    closes = [1.0 + index * 0.001 for index in range(count)]
    opens = [value - 0.0004 for value in closes]
    highs = [value + 0.001 for value in closes]
    lows = [value - 0.001 for value in closes]
    return opens, highs, lows, closes


class Profile7Tests(unittest.TestCase):
    def test_long_signal_requires_pullback_recovery_in_ordered_trend(self) -> None:
        opens, highs, lows, closes = trending_series()
        # The penultimate close is pulled just below its fast EMA; the last bar
        # recovers without disturbing the much slower trend.
        closes[-2] -= 0.012
        opens[-2] = closes[-2] + 0.001
        highs[-2], lows[-2] = opens[-2] + 0.001, closes[-2] - 0.001
        closes[-1] = 1.169
        opens[-1] = closes[-1] - 0.001
        highs[-1], lows[-1] = closes[-1] + 0.001, opens[-1] - 0.001
        signal = profile7_signal_at(opens, highs, lows, closes, len(closes) - 1)
        self.assertIsNotNone(signal)
        assert signal is not None
        self.assertIs(signal.side, OrderSide.BUY)

    def test_future_values_cannot_change_an_earlier_signal(self) -> None:
        opens, highs, lows, closes = trending_series(190)
        index = 179
        closes[index - 1] -= 0.012
        opens[index - 1] = closes[index - 1] + 0.001
        highs[index - 1], lows[index - 1] = opens[index - 1] + 0.001, closes[index - 1] - 0.001
        closes[index] = 1.169
        opens[index] = closes[index] - 0.001
        highs[index], lows[index] = closes[index] + 0.001, opens[index] - 0.001
        first = profile7_signal_at(opens, highs, lows, closes, index)
        self.assertIsNotNone(first)
        for position in range(index + 1, len(closes)):
            opens[position] = highs[position] = lows[position] = closes[position] = 99.0
        second = profile7_signal_at(opens, highs, lows, closes, index)
        self.assertEqual(first, second)

    def test_stops_are_directional_and_trailing_stop_never_retreats(self) -> None:
        self.assertAlmostEqual(initial_stop(1.20, OrderSide.BUY, 0.01), 1.18)
        self.assertAlmostEqual(initial_stop(1.20, OrderSide.SELL, 0.01), 1.22)
        self.assertAlmostEqual(
            ratchet_trailing_stop(1.18, OrderSide.BUY, 1.25, 0.01), 1.22
        )
        self.assertAlmostEqual(
            ratchet_trailing_stop(1.22, OrderSide.SELL, 1.15, 0.01), 1.18
        )
        self.assertEqual(
            ratchet_trailing_stop(1.22, OrderSide.BUY, 1.21, 0.01), 1.22
        )

    def test_invalid_contract_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Profile7Config(fast_ema_period=60, medium_ema_period=20)


if __name__ == "__main__":
    unittest.main()
