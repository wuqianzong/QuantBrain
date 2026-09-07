from __future__ import annotations

import unittest

import pandas as pd

from quantbrain.domain import OrderSide
from research.oanda_profile5.h3_pipeline import _label


class OandaProfile5H3PipelineTests(unittest.TestCase):
    def test_buy_labels_use_bid_and_sell_labels_use_ask(self) -> None:
        bid = pd.DataFrame([{"open": 1.10, "high": 1.13, "low": 1.08, "close": 1.12}])
        ask = pd.DataFrame([{"open": 1.11, "high": 1.14, "low": 1.09, "close": 1.13}])

        self.assertEqual(_label(OrderSide.BUY, 1.07, 1.125, bid, ask), (1, 1, False))
        self.assertEqual(_label(OrderSide.SELL, 1.15, 1.095, bid, ask), (1, 1, False))

    def test_ambiguous_m15_bar_is_conservatively_a_loss(self) -> None:
        bid = pd.DataFrame([{"open": 1.10, "high": 1.20, "low": 1.00, "close": 1.10}])
        ask = pd.DataFrame([{"open": 1.11, "high": 1.21, "low": 1.01, "close": 1.11}])

        self.assertEqual(_label(OrderSide.BUY, 1.05, 1.15, bid, ask), (0, 1, True))


if __name__ == "__main__":
    unittest.main()
