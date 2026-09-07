from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_rsi_dynamic_gate import (
    _trade_progress_path,
    rung_bucket,
    shrink_reference,
)


class _Trade:
    side = "BUY"
    stop_loss = 0.0
    entry_price = 1.0
    barrier_atr_h3 = 0.1


class OandaProfile5H3RsiDynamicGateTests(unittest.TestCase):
    def test_high_rungs_are_pooled(self) -> None:
        self.assertEqual(rung_bucket(1), 1)
        self.assertEqual(rung_bucket(7), 7)
        self.assertEqual(rung_bucket(20), 7)

    def test_sparse_reference_shrinks_toward_global_mean(self) -> None:
        reference = shrink_reference(70.0, 10, 60.0, prior_count=50)
        self.assertGreater(reference, 60.0)
        self.assertLess(reference, 70.0)

    def test_invalid_checkpoint_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            rung_bucket(0)

    def test_progress_path_is_not_limited_to_48_h3_bars(self) -> None:
        bars = 48 * 12 + 1
        frame = pd.DataFrame(
            {
                "low": [1.0] * bars,
                "high": [1.1] * bars,
                "close": [1.05] * bars,
            }
        )
        progresses, stopped = _trade_progress_path(_Trade(), 0, frame, frame)
        self.assertEqual(len(progresses), bars)
        self.assertFalse(stopped)


if __name__ == "__main__":
    unittest.main()
