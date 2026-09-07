from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from research.oanda_profile5.v2_pipeline import _split_for_early_stopping, _trade_metrics


class OandaProfile5V2PipelineTests(unittest.TestCase):
    def test_early_stopping_split_purges_overlapping_labels(self) -> None:
        signal_time = pd.date_range("2020-01-01", periods=1000, freq="h", tz="UTC")
        frame = pd.DataFrame(
            {
                "signal_time": signal_time,
                "label_end_time": signal_time + pd.Timedelta(hours=48),
                "LABEL": np.arange(1000) % 2,
            }
        )
        fit, validation = _split_for_early_stopping(frame)
        self.assertLess(fit.label_end_time.max(), validation.signal_time.min())

    def test_trade_metrics_use_profile5_payoff(self) -> None:
        result = _trade_metrics(
            np.asarray([0.9, 0.8, 0.1]),
            np.asarray([1, 0, 1]),
            0.5,
        )
        self.assertEqual(result["trades"], 2)
        self.assertEqual(result["net_atr_units"], 0.5)


if __name__ == "__main__":
    unittest.main()
