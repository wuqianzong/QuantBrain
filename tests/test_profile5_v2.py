from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from quantbrain.domain import Candle, OrderSide, Quote
from quantbrain.strategies.profile5_v2 import (
    CROSS_CURRENCY_INSTRUMENTS,
    PROFILE5_V2_FEATURE_NAMES,
    PROFILE5_V2_CROSS_FEATURE_NAMES,
    extract_cross_currency_features,
    extract_profile5_v2_features,
)


def candles(count: int, hours: int, slope: float) -> list[Candle]:
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    result = []
    for index in range(count):
        price = 1.05 + slope * index
        result.append(
            Candle(
                (start + timedelta(hours=index * hours)).isoformat().replace("+00:00", "Z"),
                price - slope / 2,
                price + 0.001,
                price - 0.001,
                price,
                100 + index % 24,
            )
        )
    return result


class Profile5V2FeatureTests(unittest.TestCase):
    def test_feature_schema_is_complete_and_finite(self) -> None:
        h1 = candles(320, 1, 0.0001)
        h4 = candles(320, 4, 0.0002)
        quote = Quote("EUR_USD", "2025-02-01T00:00:00Z", h1[-1].close, h1[-1].close + 0.0001)
        features = extract_profile5_v2_features(h1, h4, quote, OrderSide.BUY)
        self.assertEqual(tuple(features), PROFILE5_V2_FEATURE_NAMES)
        self.assertGreater(features["spread_atr"], 0)
        self.assertGreater(features["h4_di_imbalance"], 0)

    def test_directional_features_reverse_for_opposite_side(self) -> None:
        h1 = candles(320, 1, 0.0001)
        h4 = candles(320, 4, 0.0002)
        quote = Quote("EUR_USD", "2025-02-01T00:00:00Z", h1[-1].close, h1[-1].close + 0.0001)
        buy = extract_profile5_v2_features(h1, h4, quote, OrderSide.BUY)
        sell = extract_profile5_v2_features(h1, h4, quote, OrderSide.SELL)
        self.assertAlmostEqual(buy["h1_return_24_atr"], -sell["h1_return_24_atr"])
        self.assertAlmostEqual(buy["h4_trend_sma25_atr"], -sell["h4_trend_sma25_atr"])
        self.assertAlmostEqual(buy["h4_di_imbalance"], -sell["h4_di_imbalance"])

    def test_cross_currency_features_are_direction_aligned(self) -> None:
        histories = {
            name: candles(160, 1, 0.0001 + index * 0.00001)
            for index, name in enumerate(CROSS_CURRENCY_INSTRUMENTS)
        }
        buy = extract_cross_currency_features(histories, OrderSide.BUY)
        sell = extract_cross_currency_features(histories, OrderSide.SELL)
        self.assertEqual(tuple(buy), PROFILE5_V2_CROSS_FEATURE_NAMES)
        for name in PROFILE5_V2_CROSS_FEATURE_NAMES:
            if name != "cross_dispersion_24":
                self.assertAlmostEqual(buy[name], -sell[name])
        self.assertEqual(buy["cross_dispersion_24"], sell["cross_dispersion_24"])


if __name__ == "__main__":
    unittest.main()
