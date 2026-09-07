from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile7.backtest import metrics


class Profile7BacktestTests(unittest.TestCase):
    def test_profit_factor_uses_net_costed_returns(self) -> None:
        frame = pd.DataFrame({
            "net_pnl_atr": [2.0, -1.0, 1.0],
            "holding_days": [1.0, 2.0, 3.0],
        })
        result = metrics(frame)
        self.assertEqual(result["trades"], 3)
        self.assertAlmostEqual(result["profit_factor"], 3.0)
        self.assertAlmostEqual(result["net_atr"], 2.0)


if __name__ == "__main__":
    unittest.main()
