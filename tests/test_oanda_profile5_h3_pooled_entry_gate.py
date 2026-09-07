from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_pooled_entry_gate import _equal_market_weights


class OandaProfile5H3PooledEntryGateTests(unittest.TestCase):
    def test_market_weights_equalize_total_contribution(self) -> None:
        frame = pd.DataFrame({"instrument": ["A", "A", "A", "B"]})
        weights = _equal_market_weights(frame)
        frame["weight"] = weights
        totals = frame.groupby("instrument").weight.sum()
        self.assertAlmostEqual(float(totals["A"]), float(totals["B"]))


if __name__ == "__main__":
    unittest.main()
