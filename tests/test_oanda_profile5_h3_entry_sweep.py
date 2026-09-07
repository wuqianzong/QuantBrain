from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_entry_sweep import _wilson_95, metrics


class OandaProfile5H3EntrySweepTests(unittest.TestCase):
    def test_metrics_use_profile5_payoff_ratio(self) -> None:
        frame = pd.DataFrame(
            {
                "signal_time": pd.to_datetime(
                    ["2020-01-01T00:00:00Z", "2020-02-01T00:00:00Z", "2021-01-01T00:00:00Z"]
                ),
                "LABEL": [1, 0, 1],
            }
        )

        result = metrics(frame)

        self.assertEqual(result["trades"], 3)
        self.assertEqual(result["wins"], 2)
        self.assertAlmostEqual(result["implied_profit_factor"], 8 / 3)

    def test_wilson_interval_is_bounded(self) -> None:
        interval = _wilson_95(36, 80)
        assert interval is not None
        self.assertAlmostEqual(interval[0], 0.3457, places=3)
        self.assertAlmostEqual(interval[1], 0.5590, places=3)


if __name__ == "__main__":
    unittest.main()
