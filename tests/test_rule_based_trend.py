from __future__ import annotations

import copy
import unittest
from pathlib import Path

from quantbrain.domain import Candle, OrderSide, Quote
from quantbrain.market.indicators import macd
from quantbrain.market.snapshots import QuantBrainSnapshotBuilder
from quantbrain.strategies.rule_based_trend import (
    EntryOrderType,
    MacdCross,
    RuleBasedTrendContext,
    RuleBasedTrendConfig,
    RuleBasedTrendEntries,
    current_macd_cross,
    magic_matches_family,
    select_legacy_scope,
)
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    UptrendExitFamily,
    _bar_age_division,
)


def _candles() -> list[Candle]:
    return [
        Candle(
            time=f"2026-01-{1 + index // 24:02d}T{index % 24:02d}:00:00Z",
            open=1.0 + index * 0.0001,
            high=1.001 + index * 0.0001,
            low=0.999 + index * 0.0001,
            close=1.0002 + index * 0.0001,
            volume=100 + index,
        )
        for index in range(320)
    ]


def _trend(direction: str) -> list[dict[str, object]]:
    return [{"trend_type": direction, "slope": 0.1} for _ in range(5)]


class MetaTraderMacdTests(unittest.TestCase):
    def test_signal_is_sma_and_legacy_periods_can_be_reproduced(self) -> None:
        values = [1.0 + index * index * 0.001 for index in range(80)]
        main, signal, histogram = macd(values, 10, 21, 7)
        valid_main = [float(value) for value in main if value is not None]
        self.assertAlmostEqual(signal[-1], sum(valid_main[-7:]) / 7)
        self.assertAlmostEqual(histogram[-1], main[-1] - signal[-1])

    def test_mql_source_contract_still_uses_10_21_7(self) -> None:
        root = Path(__file__).resolve().parents[1]
        source = (
            root
            / "adapters/mql5/Experts/ForexEA/include/marketSnapshots.mq5"
        ).read_text(encoding="utf-16")
        self.assertIn(
            "getMACD(symbol,timeframe,10,21,7,PRICE_CLOSE",
            source,
        )

    def test_mql_entry_magic_contract_is_preserved(self) -> None:
        root = Path(__file__).resolve().parents[1]
        strategies = root / "adapters/mql5/Experts/ForexEA/include/strategies"
        profile1 = (strategies / "profile_1_uptrend.mqh").read_text()
        profile2 = (strategies / "profile_2_downtrend.mqh").read_text()
        self.assertIn("profile.request.magic=73834", profile1)
        self.assertIn("profile.request.magic = 63834", profile2)

    def test_macd_cross_excludes_forming_bar_and_preserves_previous_state(self) -> None:
        snapshot = {
            "macd": [-1.0, -1.0, -1.0, 1.0],
            "macd_signal": [0.0, 0.0, 0.0, 0.0],
            "macd_trend": _trend("UNCERTAIN"),
            "processed_candles": [{"endIndex": 0}] * 3,
        }
        self.assertIs(current_macd_cross(snapshot, MacdCross.DOWN), MacdCross.DOWN)

    def test_potential_state_overrides_cross_like_mql5(self) -> None:
        snapshot = {
            "macd": [-1.0, -1.0, 1.0, 1.0],
            "macd_signal": [0.0, 0.0, 0.0, 0.0],
            "macd_trend": _trend("DOWNWARD"),
            "processed_candles": [{"endIndex": 2}] * 3,
        }
        self.assertIs(current_macd_cross(snapshot), MacdCross.POTENTIAL_TOP)

    def test_scope_selection_uses_independent_ema_contract(self) -> None:
        stable = _candles()
        self.assertEqual(select_legacy_scope(stable, stable), "H4")


class RuleBasedEntryTests(unittest.TestCase):
    def setUp(self) -> None:
        builder = QuantBrainSnapshotBuilder()
        base = builder.build(_candles(), "H4")
        self.trade = copy.deepcopy(base)
        self.trade["timeframe"] = 5
        self.compared = copy.deepcopy(base)
        self.compared["timeframe"] = 15
        self.scope = copy.deepcopy(base)
        self.scope["timeframe"] = 30
        self.trend = copy.deepcopy(base)
        self.quote = Quote("EUR_USD", "2026-01-14T08:00:00Z", 1.1000, 1.1002)

    def test_magic_prefix_is_intentionally_shared(self) -> None:
        self.assertTrue(magic_matches_family(73834, 73834))
        self.assertTrue(magic_matches_family(7383401, 73834))
        self.assertTrue(magic_matches_family(738348, 73834))
        self.assertFalse(magic_matches_family(97383401, 73834))

    def test_profile1_generates_legacy_market_entry(self) -> None:
        for snapshot in (self.trade, self.compared, self.scope, self.trend):
            snapshot["rsi"][-1] = 50.0
        self.compared["sma_25_trend"] = _trend("UPWARD")
        self.compared["histogram_trend"] = _trend("UPWARD")
        self.compared["macd"][-1] = 0.002
        self.compared["macd_signal"][-1] = 0.001
        self.compared["ma_5"][-1] = 2.0
        self.compared["sma_25"][-1] = 1.0

        self.trend["adx_plus_di"][-2] = 25.0
        self.trend["adx_minus_di"][-2] = 15.0
        self.trend["histogram_trend"] = _trend("UPWARD")
        self.trend["ema_50"][-1] = 2.0
        self.trend["lwa_240"][-1] = 1.0
        self.trend["macd"][-1] = 0.002
        self.trend["ema_50_trend"] = _trend("UPWARD")
        self.trend["macd_trend"] = _trend("UPWARD")
        self.trend["rsi"][-1] = 50.0

        context = RuleBasedTrendContext(
            self.trade,
            self.compared,
            self.scope,
            self.trend,
            recent_trend="uptrend",
            trade_macd_cross=MacdCross.UP,
            compared_macd_cross=MacdCross.UP,
        )
        decision = RuleBasedTrendEntries().profile1(context, self.quote)
        self.assertIsNotNone(decision)
        assert decision is not None
        self.assertEqual(decision.legacy_magic, 73834)
        self.assertEqual(decision.order_type, EntryOrderType.MARKET)
        self.assertEqual(decision.exit_magic_prefix, "73834")

    def test_profile2_generates_market_or_limit_entry(self) -> None:
        for snapshot in (self.trade, self.compared, self.scope, self.trend):
            snapshot["rsi"][-1] = 50.0
        self.compared["sma_25_trend"] = _trend("DOWNWARD")
        self.compared["histogram_trend"] = _trend("DOWNWARD")
        self.compared["macd"][-1] = -0.002
        self.compared["macd_signal"][-1] = -0.001
        self.compared["ma_5"][-1] = 1.0
        self.compared["sma_25"][-1] = 2.0

        self.trend["adx_plus_di"][-2] = 10.0
        self.trend["adx_minus_di"][-2] = 20.0
        self.trend["histogram_trend"] = _trend("DOWNWARD")
        self.trend["ema_50"][-1] = 1.0
        self.trend["lwa_240"][-1] = 2.0
        self.trend["sma_25_trend"] = _trend("DOWNWARD")
        self.trend["sma_25"][-2] = 1.0
        self.trend["lwa_240"][-2] = 2.0
        self.trend["ema_50"][-2] = 1.5
        self.trend["rsi"][-1] = 50.0

        context = RuleBasedTrendContext(
            self.trade,
            self.compared,
            self.scope,
            self.trend,
            recent_trend="downtrend",
            trade_macd_cross=MacdCross.DOWN,
            compared_macd_cross=MacdCross.DOWN,
        )
        decision = RuleBasedTrendEntries().profile2(context, self.quote)
        self.assertIsNotNone(decision)
        assert decision is not None
        self.assertEqual(decision.legacy_magic, 63834)
        self.assertIn(decision.order_type, {EntryOrderType.MARKET, EntryOrderType.LIMIT})

        guarded = RuleBasedTrendEntries(
            RuleBasedTrendConfig(profile2_require_below_ema200=True)
        ).profile2(context, self.quote)
        self.assertIsNone(guarded)

        self.trend["ema_200"][-1] = self.quote.bid + 0.01
        guarded = RuleBasedTrendEntries(
            RuleBasedTrendConfig(profile2_require_below_ema200=True)
        ).profile2(context, self.quote)
        self.assertIsNotNone(guarded)


class RuleBasedExitTests(unittest.TestCase):
    def test_bar_age_division_supports_both_candidate_semantics(self) -> None:
        self.assertEqual(_bar_age_division(8, 10, True), 0.0)
        self.assertEqual(_bar_age_division(8, 10, False), 0.8)
        self.assertEqual(_bar_age_division(120, 100, True), 1.0)
        self.assertEqual(_bar_age_division(120, 100, False), 1.2)

    def test_p2_preserves_original_uncertain_branch(self) -> None:
        builder = QuantBrainSnapshotBuilder()
        trend = builder.build(_candles(), "H4")
        compared = copy.deepcopy(trend)
        trend["adx_main"][-2] = 30.0
        trend["adx_plus_di"][-2] = 5.0
        trend["ema_100"][-1] = 2.0
        trend["ema_200"][-1] = 1.0
        trend["sma_25"][-1] = 1.0
        trend["macd_signal"][-2] = 1.0
        position = ManagedPosition(
            position_id="p2-uncertain",
            instrument="EUR_USD",
            side=OrderSide.SELL,
            legacy_magic=63834,
            entry_price=1.031,
            current_price=1.030,
            profit_account_currency=12.0,
            stop_loss=1.050,
            take_profit=0.990,
            h4_bars_open=20,
        )
        decision, _ = DowntrendExitFamily().evaluate(
            position,
            ExitFamilyContext(trend, compared, trend, trend),
        )
        self.assertIsNotNone(decision)
        assert decision is not None
        self.assertEqual(decision.reason, "Unct")
        self.assertFalse(decision.close_immediately)

    def test_uptrend_family_accepts_shared_child_magic(self) -> None:
        builder = QuantBrainSnapshotBuilder()
        snapshot = builder.build(_candles(), "H4")
        position = ManagedPosition(
            position_id="42",
            instrument="EUR_USD",
            side=OrderSide.BUY,
            legacy_magic=7383401,
            entry_price=1.02,
            current_price=1.03,
            profit_account_currency=0.0,
            stop_loss=1.00,
            take_profit=1.10,
            h4_bars_open=1,
        )
        context = ExitFamilyContext(snapshot, snapshot, snapshot, snapshot)
        decision = UptrendExitFamily().evaluate(position, context)
        self.assertIsNotNone(decision)
        assert decision is not None
        self.assertEqual(decision.magic_family, "73834")

    def test_downtrend_family_accepts_shared_child_magic(self) -> None:
        builder = QuantBrainSnapshotBuilder()
        snapshot = builder.build(_candles(), "H4")
        position = ManagedPosition(
            position_id="43",
            instrument="EUR_USD",
            side=OrderSide.SELL,
            legacy_magic=638348,
            entry_price=1.08,
            current_price=1.07,
            profit_account_currency=0.0,
            stop_loss=1.10,
            take_profit=1.00,
            h4_bars_open=1,
        )
        context = ExitFamilyContext(snapshot, snapshot, snapshot, snapshot)
        decision, _ = DowntrendExitFamily().evaluate(position, context)
        self.assertIsNotNone(decision)
        assert decision is not None
        self.assertEqual(decision.magic_family, "63834")


if __name__ == "__main__":
    unittest.main()
