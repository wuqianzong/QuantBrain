from __future__ import annotations

import unittest

from research.oanda_profile7.development_xsmom import CURRENCY_MAP, HORIZONS


class Profile7CrossSectionalMomentumTests(unittest.TestCase):
    def test_universe_is_seven_distinct_non_usd_currencies(self) -> None:
        self.assertEqual(len(CURRENCY_MAP), 7)
        self.assertEqual(len({currency for currency, _ in CURRENCY_MAP.values()}), 7)

    def test_only_three_predeclared_formation_horizons_exist(self) -> None:
        self.assertEqual(set(HORIZONS.values()), {120, 360, 720})


if __name__ == "__main__":
    unittest.main()
