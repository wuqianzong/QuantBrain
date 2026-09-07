from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_pre2015_holdout import (
    adverse_financing_adjustment_atr,
)


class OandaProfile5H3Pre2015HoldoutTests(unittest.TestCase):
    def test_adverse_financing_is_normalized_to_atr(self) -> None:
        adjustment = adverse_financing_adjustment_atr(
            pd.Series([7.0]), pd.Series([1.20]), pd.Series([0.012]), -0.02
        )
        self.assertAlmostEqual(float(adjustment.iloc[0]), -7.0 * 0.02 / 3.65)

    def test_positive_financing_rate_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            adverse_financing_adjustment_atr(
                pd.Series([1.0]), pd.Series([1.0]), pd.Series([0.01]), 0.01
            )


if __name__ == "__main__":
    unittest.main()
