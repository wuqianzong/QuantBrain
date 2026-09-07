from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile5.h3_cross_instrument_replication import _periods


class OandaProfile5H3CrossInstrumentReplicationTests(unittest.TestCase):
    def test_period_split_is_fixed_at_2021(self) -> None:
        frame = pd.DataFrame(
            {
                "year": [2020, 2021],
                "pnl_atr": [-1.5, 2.0],
                "exit_type": ["STOP", "RSI_EXIT"],
            }
        )
        result = _periods(frame)
        self.assertEqual(result["2015_2020"]["trades"], 1)
        self.assertEqual(result["2021_2026"]["trades"], 1)

    def test_censored_trade_is_not_realized(self) -> None:
        frame = pd.DataFrame(
            {
                "year": [2026],
                "pnl_atr": [10.0],
                "exit_type": ["CENSORED"],
            }
        )
        result = _periods(frame)
        self.assertEqual(result["censored_trades"], 1)
        self.assertIsNone(result["all"])


if __name__ == "__main__":
    unittest.main()
