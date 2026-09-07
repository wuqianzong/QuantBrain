from __future__ import annotations

import unittest

from quantbrain.domain import OrderSide
from quantbrain.strategies.profile5_h3_exit import (
    H3ExitAction,
    H3RunnerState,
    evaluate_completed_m15,
)


class Profile5H3ExitPolicyTests(unittest.TestCase):
    def test_no_time_horizon_exists_and_below_checkpoint_holds(self) -> None:
        state = H3RunnerState(OrderSide.BUY, entry_price=1.10, entry_atr=0.01)
        decision = evaluate_completed_m15(state, 1.1049, [40.0] * 30)
        self.assertIs(decision.action, H3ExitAction.HOLD)
        self.assertEqual(decision.state.highest_checkpoint, 0)

    def test_weak_long_rsi_exits_at_first_checkpoint(self) -> None:
        state = H3RunnerState(OrderSide.BUY, entry_price=1.10, entry_atr=0.01)
        decision = evaluate_completed_m15(state, 1.105, [50.0] * 30)
        self.assertIs(decision.action, H3ExitAction.EXIT_RSI)
        self.assertEqual(decision.checkpoint_atr, 0.5)
        self.assertEqual(decision.state.highest_checkpoint, 1)

    def test_strong_long_rsi_holds_and_checkpoint_is_not_retested(self) -> None:
        state = H3RunnerState(OrderSide.BUY, entry_price=1.10, entry_atr=0.01)
        first = evaluate_completed_m15(state, 1.105, [65.0] * 30)
        second = evaluate_completed_m15(first.state, 1.106, [40.0] * 30)
        self.assertIs(first.action, H3ExitAction.HOLD)
        self.assertIs(second.action, H3ExitAction.HOLD)
        self.assertIsNone(second.checkpoint_atr)

    def test_short_uses_direction_aligned_rsi(self) -> None:
        state = H3RunnerState(OrderSide.SELL, entry_price=1.10, entry_atr=0.01)
        strong_downtrend = evaluate_completed_m15(state, 1.095, [35.0] * 30)
        weak_downtrend = evaluate_completed_m15(state, 1.095, [55.0] * 30)
        self.assertIs(strong_downtrend.action, H3ExitAction.HOLD)
        self.assertIs(weak_downtrend.action, H3ExitAction.EXIT_RSI)

    def test_skipped_rungs_are_recorded_once_at_highest_reached(self) -> None:
        state = H3RunnerState(OrderSide.BUY, entry_price=1.10, entry_atr=0.01)
        decision = evaluate_completed_m15(state, 1.116, [65.0] * 30)
        self.assertEqual(decision.checkpoint_atr, 1.5)
        self.assertEqual(decision.state.highest_checkpoint, 3)

    def test_invalid_rsi_window_is_rejected(self) -> None:
        state = H3RunnerState(OrderSide.BUY, entry_price=1.10, entry_atr=0.01)
        with self.assertRaisesRegex(ValueError, "exactly 30"):
            evaluate_completed_m15(state, 1.105, [60.0] * 29)


if __name__ == "__main__":
    unittest.main()
