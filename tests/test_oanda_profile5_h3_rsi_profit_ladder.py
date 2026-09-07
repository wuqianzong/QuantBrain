from __future__ import annotations

import unittest

from research.oanda_profile5.h3_rsi_profit_ladder import newly_crossed_levels


class OandaProfile5H3RsiProfitLadderTests(unittest.TestCase):
    def test_increment_crossing_is_detected_once(self) -> None:
        checked = {0.5}
        self.assertEqual(newly_crossed_levels(0.9, 1.1, checked), [1.0])

    def test_gap_can_cross_multiple_levels(self) -> None:
        self.assertEqual(newly_crossed_levels(0.4, 1.6, set()), [0.5, 1.0, 1.5])

    def test_downward_move_does_not_trigger(self) -> None:
        self.assertEqual(newly_crossed_levels(1.2, 0.8, {0.5, 1.0}), [])


if __name__ == "__main__":
    unittest.main()
