from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from research.oanda_profile5.h3_rsi_profit_crossing import (
    _directional_window,
    crossed_up,
)


class OandaProfile5H3RsiProfitCrossingTests(unittest.TestCase):
    def test_crossing_requires_upward_transition_through_level(self) -> None:
        self.assertTrue(crossed_up(0.9, 1.1, 1.0))
        self.assertFalse(crossed_up(1.1, 1.2, 1.0))
        self.assertFalse(crossed_up(0.9, 0.95, 1.0))

    def test_sell_window_is_direction_aligned(self) -> None:
        values = pd.Series([35.0, 40.0])
        np.testing.assert_array_equal(_directional_window(values, "SELL"), [65.0, 60.0])


if __name__ == "__main__":
    unittest.main()
