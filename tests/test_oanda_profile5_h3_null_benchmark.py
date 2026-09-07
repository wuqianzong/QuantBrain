from __future__ import annotations

import unittest

import numpy as np

from research.oanda_profile5.h3_null_benchmark import _outcome, _pf


class OandaProfile5H3NullBenchmarkTests(unittest.TestCase):
    def test_stop_wins_an_ambiguous_buy_bar(self) -> None:
        outcome = _outcome(
            "BUY",
            entry=1.10,
            barrier_atr=0.01,
            start=0,
            bid_low=np.asarray([1.08]),
            bid_high=np.asarray([1.13]),
            ask_low=np.asarray([1.081]),
            ask_high=np.asarray([1.131]),
        )
        self.assertEqual(outcome, 0)

    def test_target_before_stop_is_a_win(self) -> None:
        outcome = _outcome(
            "SELL",
            entry=1.10,
            barrier_atr=0.01,
            start=0,
            bid_low=np.asarray([1.09, 1.07]),
            bid_high=np.asarray([1.11, 1.12]),
            ask_low=np.asarray([1.09, 1.079]),
            ask_high=np.asarray([1.11, 1.11]),
        )
        self.assertEqual(outcome, 1)

    def test_profit_factor_uses_profile5_payoff(self) -> None:
        self.assertAlmostEqual(_pf(4, 10), 8 / 9)


if __name__ == "__main__":
    unittest.main()
