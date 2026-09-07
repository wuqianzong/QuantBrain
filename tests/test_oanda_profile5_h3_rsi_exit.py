from __future__ import annotations

import unittest

import numpy as np

from research.oanda_profile5.h3_rsi_exit import reject_rsi_strength


class OandaProfile5H3RsiExitTests(unittest.TestCase):
    def test_weak_rsi_rejects_strength_null(self) -> None:
        rejected, mean, upper = reject_rsi_strength(
            np.full(30, 45.0), reference_level=50.0, alpha=0.05
        )
        self.assertTrue(rejected)
        self.assertEqual(mean, 45.0)
        self.assertLess(upper, 50.0)

    def test_strong_rsi_does_not_reject(self) -> None:
        rejected, _, _ = reject_rsi_strength(
            np.full(30, 62.0), reference_level=60.0, alpha=0.05
        )
        self.assertFalse(rejected)

    def test_student_t_is_more_conservative_than_normal(self) -> None:
        values = np.array([46.0, 54.0] * 15)
        _, _, normal_upper = reject_rsi_strength(
            values, reference_level=55.0, alpha=0.05, critical_distribution="normal"
        )
        _, _, t_upper = reject_rsi_strength(
            values, reference_level=55.0, alpha=0.05, critical_distribution="student_t"
        )
        self.assertGreater(t_upper, normal_upper)

    def test_unknown_distribution_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            reject_rsi_strength(
                np.full(30, 50.0),
                reference_level=55.0,
                alpha=0.05,
                critical_distribution="unknown",
            )


if __name__ == "__main__":
    unittest.main()
