from __future__ import annotations

import unittest
from datetime import date, time

from research.oanda_profile7.development_fix_reversal import NEW_YORK, utc_timestamp


class Profile7FixReversalTests(unittest.TestCase):
    def test_new_york_daylight_saving_is_applied(self) -> None:
        winter = utc_timestamp(date(2020, 1, 2), time(11, 0), NEW_YORK)
        summer = utc_timestamp(date(2020, 7, 2), time(11, 0), NEW_YORK)
        self.assertEqual(winter.hour, 16)
        self.assertEqual(summer.hour, 15)


if __name__ == "__main__":
    unittest.main()
