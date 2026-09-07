from __future__ import annotations

import unittest
from pathlib import Path

from quantbrain.domain import Candle
from quantbrain.market.indicators import adx, atr, bollinger_bands, ema, macd, rsi, sma
from quantbrain.market.snapshots import QuantBrainSnapshotBuilder


class IndicatorTests(unittest.TestCase):
    def test_common_indicator_values(self) -> None:
        values = [1.0, 2.0, 3.0, 4.0]
        self.assertEqual(sma(values, 2), [None, 1.5, 2.5, 3.5])
        expected_ema = [1.0, 5.0 / 3.0, 23.0 / 9.0, 95.0 / 27.0]
        for actual, expected in zip(ema(values, 2), expected_ema):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(rsi([1.0] * 16, 14)[-1], 50.0)
        self.assertEqual(atr([2.0] * 16, [1.0] * 16, [1.5] * 16, 14)[-1], 1.0)

    def test_rsi_and_bollinger_match_metatrader_formulas(self) -> None:
        rsi_values = rsi([1.0, 2.0, 1.0, 3.0], 2)
        self.assertAlmostEqual(rsi_values[2], 50.0)
        self.assertAlmostEqual(rsi_values[3], 100.0 - 100.0 / 6.0)

        upper, middle, lower = bollinger_bands([1.0, 2.0, 3.0], 3, 2.0)
        deviation = (2.0 / 3.0) ** 0.5
        self.assertAlmostEqual(middle[2], 2.0)
        self.assertAlmostEqual(upper[2], 2.0 + 2.0 * deviation)
        self.assertAlmostEqual(lower[2], 2.0 - 2.0 * deviation)

    def test_atr_matches_metatrader_rolling_true_range_average(self) -> None:
        high = [10.0, 12.0, 13.0, 15.0, 16.0]
        low = [9.0, 10.0, 11.0, 12.0, 14.0]
        close = [9.5, 11.0, 12.0, 14.0, 15.0]
        values = atr(high, low, close, 3)
        self.assertEqual(values[:3], [None, None, None])
        self.assertAlmostEqual(values[3], 2.5)
        self.assertAlmostEqual(values[4], 7.0 / 3.0)

    def test_adx_matches_metatrader_standard_ema_algorithm(self) -> None:
        high = [10.0, 12.0, 13.0, 15.0, 16.0]
        low = [9.0, 10.0, 11.0, 12.0, 14.0]
        close = [9.5, 11.0, 12.0, 14.0, 15.0]
        main, plus, minus = adx(high, low, close, 3)
        expected_main = [0.0, 50.0, 75.0, 87.5, 93.75]
        expected_plus = [0.0, 40.0, 45.0, 335.0 / 6.0, 635.0 / 12.0]
        for actual, expected in zip(main, expected_main):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(plus, expected_plus):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(minus, [0.0] * 5)

    def test_macd_uses_metatrader_ema_seed_and_sma_signal(self) -> None:
        main, signal, histogram = macd([1.0, 2.0, 3.0, 4.0], 2, 3, 2)
        expected_main = [0.0, 1.0 / 6.0, 11.0 / 36.0, 85.0 / 216.0]
        for actual, expected in zip(main, expected_main):
            self.assertAlmostEqual(actual, expected)
        self.assertIsNone(signal[0])
        self.assertAlmostEqual(signal[1], 1.0 / 12.0)
        self.assertAlmostEqual(signal[3], (11.0 / 36.0 + 85.0 / 216.0) / 2.0)
        self.assertAlmostEqual(histogram[3], main[3] - signal[3])

    def test_mql_indicator_source_contract(self) -> None:
        root = Path(__file__).resolve().parents[1]
        source = (
            root / "adapters/mql5/Experts/ForexEA/include/marketSnapshots.mq5"
        ).read_text(encoding="utf-16")
        indicator_source = (
            root / "adapters/mql5/Experts/ForexEA/include/indicators.mq5"
        ).read_text(encoding="utf-16")
        self.assertIn("getMACD(symbol,timeframe,10,21,7,PRICE_CLOSE", source)
        self.assertIn("getMovingAverage(symbol,timeframe,5,MODE_SMA,PRICE_CLOSE", source)
        self.assertIn("getMovingAverage(symbol,timeframe,25,MODE_SMA,PRICE_CLOSE", source)
        self.assertIn("getMovingAverage(symbol,timeframe,50,MODE_SMA,PRICE_CLOSE", source)
        self.assertIn("getMovingAverage(symbol,timeframe,100,MODE_SMA,PRICE_CLOSE", source)
        self.assertIn("getMovingAverage(symbol,timeframe,200,MODE_EMA,PRICE_CLOSE", source)
        self.assertIn("getMovingAverage(symbol,timeframe,240,MODE_EMA,PRICE_CLOSE", source)
        self.assertIn("getRSI(symbol, timeframe, rsiPeriod, rsiAppliedPrice", source)
        self.assertIn("getADX(symbol,timeframe, 14, 0", source)
        self.assertIn("getBollingerBands(symbol,timeframe, 20, 2, PRICE_CLOSE", source)
        self.assertIn("getATR(symbol,timeframe,14,0", source)
        self.assertIn("iADX(symbol, timeframe, period)", indicator_source)
        self.assertNotIn("iADXWilder(symbol, timeframe, period)", indicator_source)

    def test_snapshot_preserves_legacy_field_contract(self) -> None:
        candles = [
            Candle(
                time=f"2026-01-{1 + index // 24:02d}T{index % 24:02d}:00:00Z",
                open=1.0 + index * 0.0001,
                high=1.001 + index * 0.0001,
                low=0.999 + index * 0.0001,
                close=1.0002 + index * 0.0001,
                volume=100 + index,
            )
            for index in range(320)
        ]
        snapshot = QuantBrainSnapshotBuilder().build(candles, "H1")

        self.assertEqual(snapshot["timeframe"], 16385)
        self.assertEqual(len(snapshot["candles"]), 50)
        self.assertEqual(len(snapshot["ema_50"]), 50)
        expected_sma_50 = sum(candle.close for candle in candles[-50:]) / 50
        self.assertAlmostEqual(snapshot["ema_50"][-1], expected_sma_50)
        self.assertEqual(snapshot["recent_high"], candles[-101].high)


if __name__ == "__main__":
    unittest.main()
