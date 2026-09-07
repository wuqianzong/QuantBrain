from __future__ import annotations

import unittest

from research.oanda_profile5.h3_rsi_unlimited_horizon import simulation_bar_count


class OandaProfile5H3RsiUnlimitedHorizonTests(unittest.TestCase):
    def test_capped_count_uses_smaller_of_cap_and_available_data(self) -> None:
        self.assertEqual(simulation_bar_count(100, 1000, 576), 576)
        self.assertEqual(simulation_bar_count(900, 1000, 576), 100)

    def test_unlimited_count_uses_all_remaining_data(self) -> None:
        self.assertEqual(simulation_bar_count(100, 1000, None), 900)


if __name__ == "__main__":
    unittest.main()
