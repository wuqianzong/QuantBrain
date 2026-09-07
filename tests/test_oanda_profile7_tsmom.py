from __future__ import annotations

import unittest

import pandas as pd

from research.oanda_profile7.development_tsmom import majority_direction


class Profile7TsmomTests(unittest.TestCase):
    def test_majority_vote_uses_only_past_and_current_closes(self) -> None:
        values = pd.Series([float(index + 1) for index in range(20)])
        first = majority_direction(values, (2, 4, 6)).iloc[10]
        values.iloc[11:] = -999.0
        second = majority_direction(values, (2, 4, 6)).iloc[10]
        self.assertEqual(first, second)
        self.assertEqual(first, 1)


if __name__ == "__main__":
    unittest.main()
