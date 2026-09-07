from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_portfolio_cooldown_sweep import (
    select_one_position_with_cooldown,
)


class OandaProfile5H3PortfolioCooldownSweepTests(unittest.TestCase):
    def test_cooldown_delays_next_entry(self) -> None:
        trades = pd.DataFrame(
            {
                "decision_time": pd.to_datetime(
                    ["2026-01-01T00:00Z", "2026-01-01T03:00Z", "2026-01-01T06:00Z"]
                ),
                "release_time": pd.to_datetime(
                    ["2026-01-01T02:00Z", "2026-01-01T04:00Z", "2026-01-01T07:00Z"]
                ),
            }
        )
        selected = select_one_position_with_cooldown(trades, 3)
        self.assertEqual(selected.decision_time.tolist(), [
            pd.Timestamp("2026-01-01T00:00Z"),
            pd.Timestamp("2026-01-01T06:00Z"),
        ])

    def test_negative_cooldown_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            select_one_position_with_cooldown(pd.DataFrame(), -1)


if __name__ == "__main__":
    unittest.main()
