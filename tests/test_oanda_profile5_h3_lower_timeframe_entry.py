from __future__ import annotations

import unittest
from types import SimpleNamespace

import pandas as pd

from quantbrain.domain import OrderSide
from research.oanda_profile5.h3_lower_timeframe_entry import entry_condition


class OandaProfile5H3LowerTimeframeEntryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.signal = SimpleNamespace(signal_band=1.10, signal_high=1.12, signal_low=1.08)

    def test_directional_confirmation_must_remain_outside_band(self) -> None:
        confirmed = pd.Series({"open": 1.105, "high": 1.12, "low": 1.10, "close": 1.115})
        rejected = pd.Series({"open": 1.105, "high": 1.11, "low": 1.09, "close": 1.095})
        self.assertTrue(entry_condition("directional_confirmation", OrderSide.BUY, confirmed, self.signal))
        self.assertFalse(entry_condition("directional_confirmation", OrderSide.BUY, rejected, self.signal))

    def test_retest_requires_touch_and_close_back_outside(self) -> None:
        retest = pd.Series({"open": 1.101, "high": 1.115, "low": 1.099, "close": 1.11})
        no_touch = pd.Series({"open": 1.105, "high": 1.115, "low": 1.104, "close": 1.11})
        self.assertTrue(entry_condition("band_retest_resume", OrderSide.BUY, retest, self.signal))
        self.assertFalse(entry_condition("band_retest_resume", OrderSide.BUY, no_touch, self.signal))

    def test_extreme_break_is_directional(self) -> None:
        sell_break = pd.Series({"open": 1.09, "high": 1.10, "low": 1.07, "close": 1.075})
        self.assertTrue(entry_condition("signal_extreme_break", OrderSide.SELL, sell_break, self.signal))


if __name__ == "__main__":
    unittest.main()
