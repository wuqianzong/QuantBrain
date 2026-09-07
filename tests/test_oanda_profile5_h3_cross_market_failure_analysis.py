from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_cross_market_failure_analysis import (
    auc_higher_predicts_win,
)


class OandaProfile5H3CrossMarketFailureAnalysisTests(unittest.TestCase):
    def test_auc_detects_perfect_higher_ordering(self) -> None:
        auc = auc_higher_predicts_win(
            pd.Series([3.0, 4.0, 1.0, 2.0]),
            pd.Series([True, True, False, False]),
        )
        self.assertEqual(auc, 1.0)

    def test_auc_requires_both_outcomes(self) -> None:
        with self.assertRaises(ValueError):
            auc_higher_predicts_win(
                pd.Series([1.0, 2.0]), pd.Series([True, True])
            )


if __name__ == "__main__":
    unittest.main()
