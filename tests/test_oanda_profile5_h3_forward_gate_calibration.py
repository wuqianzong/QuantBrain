from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_forward_gate_calibration import (
    normal_approximation_power,
    required_sample_size_for_power,
    rolling_gate_summary,
)


class OandaProfile5H3ForwardGateCalibrationTests(unittest.TestCase):
    def test_rolling_windows_use_requested_trade_count(self) -> None:
        trades = pd.DataFrame(
            {
                "decision_time": pd.date_range("2026-01-01", periods=4, freq="D", tz="UTC"),
                "release_time": pd.date_range("2026-01-02", periods=4, freq="D", tz="UTC"),
                "pnl_costed_atr": [2.0, -1.0, 2.0, -1.0],
            }
        )
        result = rolling_gate_summary(trades, 2)
        self.assertEqual(result["rolling_windows"], 3)
        self.assertEqual(result["sample_size"], 2)

    def test_invalid_sample_size_is_rejected(self) -> None:
        trades = pd.DataFrame()
        with self.assertRaises(ValueError):
            rolling_gate_summary(trades, 1)

    def test_power_and_required_sample_are_consistent(self) -> None:
        required = required_sample_size_for_power(0.10, 2.0)
        self.assertGreaterEqual(normal_approximation_power(0.10, 2.0, required), 0.80)
        self.assertLess(normal_approximation_power(0.10, 2.0, required - 1), 0.80)

    def test_required_sample_rejects_nonpositive_edge(self) -> None:
        with self.assertRaises(ValueError):
            required_sample_size_for_power(0.0, 2.0)


if __name__ == "__main__":
    unittest.main()
