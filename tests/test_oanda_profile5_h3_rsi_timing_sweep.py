from __future__ import annotations

import unittest

from research.oanda_profile5.h3_rsi_timing_sweep import timing_triggered


class OandaProfile5H3RsiTimingSweepTests(unittest.TestCase):
    def test_adverse_one_atr_requires_close_at_or_below_minus_one(self) -> None:
        schedule = {"kind": "adverse_close", "value": 1.0}
        self.assertFalse(timing_triggered(schedule, 40, -0.99, 0.2))
        self.assertTrue(timing_triggered(schedule, 40, -1.0, 0.2))

    def test_giveback_requires_prior_one_atr_progress(self) -> None:
        schedule = {"kind": "giveback", "value": 0.5}
        self.assertFalse(timing_triggered(schedule, 40, 0.4, 0.99))
        self.assertTrue(timing_triggered(schedule, 40, 0.4, 1.0))

    def test_fixed_schedule_triggers_only_on_exact_bar(self) -> None:
        schedule = {"kind": "fixed_bar", "value": 60.0}
        self.assertFalse(timing_triggered(schedule, 59, 0.0, 0.0))
        self.assertTrue(timing_triggered(schedule, 60, 0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
