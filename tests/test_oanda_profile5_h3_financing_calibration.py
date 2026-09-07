from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_financing_calibration import (
    annual_rate_to_pips_per_financing_day,
    financing_adjusted_pnl,
    financing_days_held,
)


class OandaProfile5H3FinancingCalibrationTests(unittest.TestCase):
    def test_rate_converts_to_signed_pips(self) -> None:
        self.assertAlmostEqual(
            annual_rate_to_pips_per_financing_day(-0.0219, 1.16138),
            -0.696828,
            places=8,
        )
        self.assertAlmostEqual(
            annual_rate_to_pips_per_financing_day(0.0204, 156.2535, 0.01),
            0.8733072329,
            places=8,
        )

    def test_wednesday_rollover_charges_three_days(self) -> None:
        entry = pd.Timestamp("2026-09-09T20:00:00Z")  # 16:00 New York
        release = pd.Timestamp("2026-09-09T22:00:00Z")
        self.assertEqual(financing_days_held(entry, release), 3)

    def test_no_charge_when_closed_before_rollover(self) -> None:
        entry = pd.Timestamp("2026-09-09T18:00:00Z")
        release = pd.Timestamp("2026-09-09T20:30:00Z")
        self.assertEqual(financing_days_held(entry, release), 0)

    def test_long_is_debited_and_short_is_credited(self) -> None:
        common = {
            "pnl_atr": [1.0, 1.0],
            "barrier_atr_h3": [0.002, 0.002],
            "decision_time": pd.to_datetime(
                ["2026-09-09T20:00:00Z", "2026-09-09T20:00:00Z"]
            ),
            "release_time": pd.to_datetime(
                ["2026-09-09T22:00:00Z", "2026-09-09T22:00:00Z"]
            ),
            "side": ["BUY", "SELL"],
        }
        adjusted = financing_adjusted_pnl(
            pd.DataFrame(common), slippage_pips_per_side=0.0
        )
        self.assertLess(adjusted.iloc[0], 1.0)
        self.assertGreater(adjusted.iloc[1], 1.0)


if __name__ == "__main__":
    unittest.main()
