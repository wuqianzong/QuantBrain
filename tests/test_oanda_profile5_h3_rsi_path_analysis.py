from __future__ import annotations

import unittest

from research.oanda_profile5.h3_rsi_path_analysis import directional_rsi


class OandaProfile5H3RsiPathAnalysisTests(unittest.TestCase):
    def test_buy_rsi_is_already_direction_aligned(self) -> None:
        self.assertEqual(directional_rsi(63.0, "BUY"), 63.0)

    def test_sell_rsi_below_40_maps_to_strength_above_60(self) -> None:
        self.assertEqual(directional_rsi(37.0, "SELL"), 63.0)


if __name__ == "__main__":
    unittest.main()
