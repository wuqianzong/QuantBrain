from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_replication_panel import slippage_adjusted_pnl


class OandaProfile5H3ReplicationPanelTests(unittest.TestCase):
    def test_round_trip_slippage_is_normalized_by_entry_atr(self) -> None:
        result = slippage_adjusted_pnl(
            pd.Series([1.0]), pd.Series([0.002]), 0.0001, 0.10
        )
        self.assertAlmostEqual(float(result.iloc[0]), 0.99)

    def test_invalid_cost_inputs_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            slippage_adjusted_pnl(pd.Series([1.0]), pd.Series([0.1]), 0.0)


if __name__ == "__main__":
    unittest.main()
