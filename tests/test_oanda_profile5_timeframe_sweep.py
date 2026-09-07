from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.timeframe_sweep import aggregate


class OandaProfile5TimeframeSweepTests(unittest.TestCase):
    def test_aggregate_builds_complete_ohlcv_bars(self) -> None:
        index = pd.date_range("2026-01-01", periods=4, freq="15min", tz="UTC")
        source = pd.DataFrame(
            {
                "open": [1.00, 1.01, 1.02, 1.03],
                "high": [1.02, 1.03, 1.04, 1.05],
                "low": [0.99, 1.00, 1.01, 1.02],
                "close": [1.01, 1.02, 1.03, 1.04],
                "volume": [10, 20, 30, 40],
            },
            index=index,
        )

        result = aggregate(source, 30)

        self.assertEqual(len(result), 2)
        self.assertEqual(result.iloc[0].to_dict(), {
            "open": 1.00,
            "high": 1.03,
            "low": 0.99,
            "close": 1.02,
            "volume": 30.0,
        })

    def test_aggregate_discards_incomplete_bars(self) -> None:
        index = pd.to_datetime(
            ["2026-01-01T00:00:00Z", "2026-01-01T00:15:00Z", "2026-01-01T00:30:00Z"]
        )
        source = pd.DataFrame(
            {
                "open": [1.00, 1.01, 1.02],
                "high": [1.02, 1.03, 1.04],
                "low": [0.99, 1.00, 1.01],
                "close": [1.01, 1.02, 1.03],
                "volume": [10, 20, 30],
            },
            index=index,
        )

        result = aggregate(source, 30)

        self.assertEqual(list(result.index), [index[0]])


if __name__ == "__main__":
    unittest.main()
