from __future__ import annotations

import unittest

from research.oanda_profile5.h3_rsi_uncapped_runner import (
    alpha_for_checkpoint,
    highest_new_checkpoint,
)


class OandaProfile5H3RsiUncappedRunnerTests(unittest.TestCase):
    def test_checkpoint_advances_in_half_atr_steps(self) -> None:
        self.assertIsNone(highest_new_checkpoint(0.49, 1))
        self.assertEqual(highest_new_checkpoint(0.50, 1), 1)
        self.assertEqual(highest_new_checkpoint(1.61, 2), 3)

    def test_alpha_spending_never_exceeds_family_budget(self) -> None:
        spent = sum(alpha_for_checkpoint("alpha_spending_family_5pct", k) for k in range(1, 1000))
        self.assertLess(spent, 0.05)
        self.assertGreater(spent, 0.049)

    def test_unknown_alpha_policy_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            alpha_for_checkpoint("unknown", 1)


if __name__ == "__main__":
    unittest.main()
