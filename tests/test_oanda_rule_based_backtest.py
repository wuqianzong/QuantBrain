from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_rule_based.backtest import _metrics, metatrader_benchmark


class OandaRuleBasedBacktestTests(unittest.TestCase):
    def test_metrics_include_cost_aware_profit_factor_and_drawdown(self) -> None:
        frame = pd.DataFrame({
            "net_usd": [2.0, -1.0, 3.0],
            "net_r": [1.0, -0.5, 1.5],
            "holding_hours": [4.0, 8.0, 12.0],
        })
        result = _metrics(frame)
        self.assertEqual(result["trades"], 3)
        self.assertEqual(result["profit_factor"], 5.0)
        self.assertEqual(result["maximum_drawdown_usd"], 1.0)

    def test_metatrader_reference_is_parsed_as_closed_trades(self) -> None:
        result = metatrader_benchmark()
        self.assertEqual(result["closed_trades"], 362)
        self.assertAlmostEqual(result["net_usd"], 506.99, places=2)


if __name__ == "__main__":
    unittest.main()
