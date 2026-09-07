from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_two_instrument_portfolio import (
    compounded_realized_equity,
    concurrency_summary,
)


class OandaProfile5H3TwoInstrumentPortfolioTests(unittest.TestCase):
    def test_concurrency_counts_release_before_same_time_entry(self) -> None:
        frame = pd.DataFrame(
            {
                "decision_time": pd.to_datetime(
                    ["2026-01-01T00:00Z", "2026-01-01T01:00Z", "2026-01-01T02:00Z"]
                ),
                "release_time": pd.to_datetime(
                    ["2026-01-01T02:00Z", "2026-01-01T03:00Z", "2026-01-01T04:00Z"]
                ),
            }
        )
        result = concurrency_summary(frame)
        self.assertEqual(result["maximum_simultaneous_positions"], 2)

    def test_compounding_scales_atr_by_stop_distance(self) -> None:
        frame = pd.DataFrame(
            {
                "decision_time": pd.to_datetime(
                    ["2025-01-01T00:00Z", "2026-01-01T00:00Z"]
                ),
                "release_time": pd.to_datetime(
                    ["2025-01-02T00:00Z", "2026-01-02T00:00Z"]
                ),
                "pnl_costed_atr": [1.5, -1.5],
            }
        )
        result = compounded_realized_equity(frame, 0.01)
        self.assertAlmostEqual(result["terminal_equity_multiple"], 0.9999)
        self.assertEqual(result["maximum_nominal_stop_risk_with_two_positions"], 0.02)


if __name__ == "__main__":
    unittest.main()
