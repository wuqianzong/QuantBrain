from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_portfolio_cost_validation import (
    adjusted_pnl,
    select_with_concurrency_cap,
)


class OandaProfile5H3PortfolioCostValidationTests(unittest.TestCase):
    def test_one_position_policy_skips_overlapping_trade(self) -> None:
        trades = pd.DataFrame(
            {
                "decision_time": pd.to_datetime(
                    ["2026-01-01T00:00Z", "2026-01-01T01:00Z", "2026-01-01T03:00Z"]
                ),
                "release_time": pd.to_datetime(
                    ["2026-01-01T02:00Z", "2026-01-01T02:00Z", "2026-01-01T04:00Z"]
                ),
            }
        )
        selected = select_with_concurrency_cap(trades, 1)
        self.assertEqual(selected.index.size, 2)
        self.assertEqual(selected.decision_time.iloc[1], pd.Timestamp("2026-01-01T03:00Z"))

    def test_costs_reduce_pnl_in_atr_units(self) -> None:
        trades = pd.DataFrame(
            {"pnl_atr": [1.0], "barrier_atr_h3": [0.002], "exit_m15_bar": [96]}
        )
        result = adjusted_pnl(trades, slippage_pips_per_side=0.5, financing_pips_per_day=0.5)
        self.assertAlmostEqual(float(result.iloc[0]), 0.925)

    def test_invalid_concurrency_cap_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            select_with_concurrency_cap(pd.DataFrame(), 0)


if __name__ == "__main__":
    unittest.main()
