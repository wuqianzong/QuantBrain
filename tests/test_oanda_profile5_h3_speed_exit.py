from __future__ import annotations

import unittest

import numpy as np

from research.oanda_profile5.h3_speed_exit import (
    hac_mean_standard_error,
    reject_sufficient_speed,
)


class OandaProfile5H3SpeedExitTests(unittest.TestCase):
    def test_flat_speed_rejects_positive_required_speed(self) -> None:
        rejected, mean, upper = reject_sufficient_speed(
            np.zeros(30), required_speed=0.01, alpha=0.05
        )
        self.assertTrue(rejected)
        self.assertEqual(mean, 0.0)
        self.assertLess(upper, 0.01)

    def test_fast_speed_does_not_reject(self) -> None:
        rejected, _, _ = reject_sufficient_speed(
            np.full(30, 0.02), required_speed=0.01, alpha=0.05
        )
        self.assertFalse(rejected)

    def test_hac_standard_error_is_positive(self) -> None:
        self.assertGreater(hac_mean_standard_error(np.arange(30, dtype=float)), 0.0)


if __name__ == "__main__":
    unittest.main()
