from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from quantbrain.domain import Candle, OrderSide, Quote
from quantbrain.services.oanda_rule_based_trend import (
    OandaRuleBasedTrendTrader,
    RuleBasedOandaSettings,
    _h4_bars_open,
    _parse_time,
    _profile_for_magic,
    _trade_identity,
)
from quantbrain.strategies.rule_based_trend import EntryOrderType, RuleBasedEntryDecision
from quantbrain.strategies.rule_based_trend_exits import (
    PositionProtectionDecision,
    SellProfitTrack,
)


class _Config:
    allow_order_submission = False


class FakeRuleBroker:
    config = _Config()

    def __init__(self) -> None:
        self.timeframes: list[str] = []
        self.pending_orders: list[dict] = []
        self.cancelled_orders: list[str] = []

    def get_candles(self, instrument, granularity, count, price="M"):
        self.timeframes.append(granularity)
        step = {"M5": 300, "M15": 900, "M30": 1800, "H4": 14400}[granularity]
        return [
            Candle(
                time=f"2026-01-{1 + index // 24:02d}T{index % 24:02d}:00:00Z",
                open=1.0 + index * 0.00001,
                high=1.001 + index * 0.00001,
                low=0.999 + index * 0.00001,
                close=1.0002 + index * 0.00001,
                volume=100,
            )
            for index in range(320)
        ]

    def get_quote(self, instrument):
        return Quote(instrument, "2026-01-14T08:00:00Z", 1.003, 1.0032)

    def get_open_trades(self):
        return []

    def get_pending_orders(self):
        return list(self.pending_orders)

    def get_pricing_context(self, instruments):
        return {"homeConversions": [{"currency": "USD", "accountGain": "1.35", "accountLoss": "1.36"}]}

    def get_account_instruments(self, instruments):
        return [{"name": instruments[0], "displayPrecision": 5}]

    def get_account_summary(self):
        return {"hedgingEnabled": False}

    def submit_order(self, intent):
        raise AssertionError("dry run must not submit")

    def replace_trade_orders(self, trade_id, stop_loss, take_profit):
        raise AssertionError("dry run must not replace orders")

    def close_trade(self, trade_id):
        raise AssertionError("dry run must not close")

    def cancel_order(self, order_id):
        self.cancelled_orders.append(str(order_id))


class OandaRuleBasedTrendTests(unittest.TestCase):
    def test_order_units_are_independent_from_exit_threshold_scale(self) -> None:
        broker = FakeRuleBroker()
        broker.config = SimpleNamespace(allow_order_submission=True)
        submitted = []
        broker.submit_order = lambda intent: (  # type: ignore[method-assign]
            submitted.append(intent)
            or SimpleNamespace(accepted=True, broker_order_id="42")
        )
        trader = OandaRuleBasedTrendTrader(
            broker,
            RuleBasedOandaSettings(
                units=1000,
                exit_threshold_scale=0.75,
                profile_1_units=1000,
                profile_1_exit_threshold_scale=0.75,
            ),
        )
        decision = RuleBasedEntryDecision(
            profile=1,
            strategy_id="rule_profile_1_uptrend",
            side=OrderSide.BUY,
            order_type=EntryOrderType.MARKET,
            entry_price=150.0,
            stop_loss=149.0,
            take_profit=157.0,
            legacy_magic=73834,
            exit_magic_prefix="73834",
            expiration_minutes=60,
            reason="test",
        )

        trader._submit_entry(decision, "2026-09-28T00:00:00Z")

        self.assertEqual(submitted[0].units, 1000)
        self.assertEqual(trader.settings.exit_scale_for_profile(1), 0.75)

    def test_entry_above_server_unit_cap_is_blocked_before_broker_submission(self) -> None:
        broker = FakeRuleBroker()
        broker.config = SimpleNamespace(allow_order_submission=True)
        submitted = []
        broker.submit_order = lambda intent: submitted.append(intent)  # type: ignore[method-assign]
        trader = OandaRuleBasedTrendTrader(
            broker,
            RuleBasedOandaSettings(units=1500, maximum_order_units=1000),
        )
        decision = RuleBasedEntryDecision(
            profile=1,
            strategy_id="rule_profile_1_uptrend",
            side=OrderSide.BUY,
            order_type=EntryOrderType.MARKET,
            entry_price=1.1,
            stop_loss=1.09,
            take_profit=1.12,
            legacy_magic=73834,
            exit_magic_prefix="73834",
            expiration_minutes=60,
            reason="test",
        )

        action = trader._submit_entry(decision, "2026-09-28T00:00:00Z")

        self.assertEqual(submitted, [])
        self.assertEqual(action["execution_block_reason"], "maximum_order_units_exceeded")
        self.assertFalse(action["accepted"])

    def test_trade_identity_round_trips_legacy_magic(self) -> None:
        trade = {"id": "7", "clientExtensions": {"comment": "QuantBrain|m=73834|p=1"}}
        self.assertEqual(_trade_identity(trade), ("7", 73834))

    def test_trade_identity_routes_child_magic_by_first_five_digits(self) -> None:
        uptrend = {"id": "8", "clientExtensions": {"comment": "QuantBrain|m=7383401|p=5"}}
        downtrend = {"id": "9", "clientExtensions": {"comment": "QuantBrain|m=638348|p=8"}}
        unrelated = {"id": "10", "clientExtensions": {"comment": "QuantBrain|m=173834|p=9"}}
        self.assertEqual(_trade_identity(uptrend), ("8", 7383401))
        self.assertEqual(_trade_identity(downtrend), ("9", 638348))
        self.assertIsNone(_trade_identity(unrelated))
        self.assertEqual(_profile_for_magic(7383401), 1)
        self.assertEqual(_profile_for_magic(638348), 2)

    def test_h4_bar_age_uses_position_open_time(self) -> None:
        candles = [
            {"time": "2026-01-01T01:00:00Z"},
            {"time": "2026-01-01T05:00:00Z"},
            {"time": "2026-01-01T09:00:00Z"},
            {"time": "2026-01-01T13:00:00Z"},
        ]
        self.assertEqual(_h4_bars_open("2026-01-01T01:30:00Z", candles), 3)
        self.assertEqual(_h4_bars_open("2026-01-01T04:59:00Z", candles), 3)
        self.assertEqual(_h4_bars_open("2026-01-01T05:01:00Z", candles), 2)

    def test_parse_time_and_h4_age_support_nanosecond_timestamps(self) -> None:
        parsed_open = _parse_time("2026-10-06T09:00:23.610256932Z")
        self.assertEqual(parsed_open.year, 2026)
        self.assertEqual(parsed_open.month, 10)
        self.assertEqual(parsed_open.day, 6)
        self.assertEqual(parsed_open.hour, 9)
        self.assertEqual(parsed_open.minute, 0)
        self.assertEqual(parsed_open.second, 23)
        self.assertEqual(parsed_open.microsecond, 610256)

        parsed_candle = _parse_time("2026-10-06T09:00:00.000000000Z")
        self.assertEqual(parsed_candle.microsecond, 0)

        candles = [
            {"time": "2026-10-06T01:00:00.000000000Z"},
            {"time": "2026-10-06T05:00:00.000000000Z"},
            {"time": "2026-10-06T09:00:00.000000000Z"},
            {"time": "2026-10-06T13:00:00.000000000Z"},
        ]
        # Position opened at 09:00:23.610256932Z is on the 09:00 bar (index 2), 1 bar from latest (index 3)
        self.assertEqual(_h4_bars_open("2026-10-06T09:00:23.610256932Z", candles), 1)

    def test_dry_run_builds_all_legacy_timeframes_without_broker_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            broker = FakeRuleBroker()
            trader = OandaRuleBasedTrendTrader(
                broker,
                RuleBasedOandaSettings(
                    candle_count=320,
                    state_path=Path(directory) / "state.json",
                ),
            )
            result = trader.run_once()
        self.assertEqual(broker.timeframes, ["M5", "M15", "M30", "H4"])
        self.assertIn(result["scope"], {"M30", "H4"})
        self.assertIn(
            result["entry_results"]["profile_1"]["status"],
            {"CRITERIA_NOT_MET", "ENTRY_BLOCKED", "ENTRY_ACTION_CREATED"},
        )
        self.assertEqual(result["risk_management"]["open_positions_checked"], 0)
        self.assertEqual(result["risk_management"]["exit_actions_created"], 0)

    def test_market_context_discards_forming_candles(self) -> None:
        class IncompleteTailBroker(FakeRuleBroker):
            def get_candles(self, instrument, granularity, count, price="M"):
                candles = list(super().get_candles(instrument, granularity, count, price))
                candles[-1] = Candle(
                    time=candles[-1].time,
                    open=candles[-1].open,
                    high=candles[-1].high,
                    low=candles[-1].low,
                    close=candles[-1].close + 0.01,
                    volume=candles[-1].volume,
                    complete=False,
                )
                return candles

        broker = IncompleteTailBroker()
        trader = OandaRuleBasedTrendTrader(
            broker, RuleBasedOandaSettings(candle_count=320)
        )

        market = trader._market_context()

        self.assertEqual(
            market["M5"]["candles"][-1]["time"],
            "2026-01-14T06:00:00Z",
        )
        self.assertEqual(market["frequency_h4_bar"], "2026-01-14T07:00:00Z")

    def test_strategy_evaluates_each_completed_m5_bar_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            broker = FakeRuleBroker()
            trader = OandaRuleBasedTrendTrader(
                broker,
                RuleBasedOandaSettings(
                    candle_count=320,
                    state_path=Path(directory) / "state.json",
                ),
            )

            first = trader.run_once()
            second = trader.run_once()

        self.assertTrue(first["strategy_clock"]["evaluated"])
        self.assertFalse(second["strategy_clock"]["evaluated"])
        self.assertEqual(
            second["entry_results"]["profile_1"]["status"],
            "WAITING_FOR_NEW_COMPLETED_M5",
        )
        self.assertEqual(
            second["entry_results"]["profile_2"]["status"],
            "WAITING_FOR_NEW_COMPLETED_M5",
        )

    def test_disabled_profile_cancels_pending_entry_without_disabling_exits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            broker = FakeRuleBroker()
            broker.config = SimpleNamespace(allow_order_submission=True)
            broker.pending_orders = [
                {
                    "id": "88",
                    "clientExtensions": {"comment": "QuantBrain|m=63834|p=2"},
                }
            ]
            trader = OandaRuleBasedTrendTrader(
                broker,
                RuleBasedOandaSettings(
                    candle_count=320,
                    enabled_profiles=(),
                    state_path=Path(directory) / "state.json",
                ),
            )
            result = trader.run_once()
        self.assertEqual(broker.cancelled_orders, ["88"])
        self.assertEqual(result["enabled_profiles"], [])
        self.assertEqual(result["entry_results"]["profile_1"]["status"], "ENTRY_DISABLED")
        self.assertEqual(result["entry_results"]["profile_2"]["status"], "ENTRY_DISABLED")
        self.assertEqual(result["actions"][0]["kind"], "PENDING_CANCEL")

    def test_exit_check_does_not_replace_identical_rounded_protection(self) -> None:
        broker = FakeRuleBroker()
        broker.config = SimpleNamespace(allow_order_submission=True)
        trader = OandaRuleBasedTrendTrader(broker, RuleBasedOandaSettings())
        trader._display_precision = 5
        trader.downtrend_exit = SimpleNamespace(
            evaluate=lambda position, context, track: (
                PositionProtectionDecision(
                    position_id=position.position_id,
                    magic_family="63834",
                    stop_loss=1.101231,
                    take_profit=1.079999,
                    reason="Mmt1",
                ),
                SellProfitTrack(),
            )
        )
        trade = {
            "id": "21",
            "instrument": "EUR_USD",
            "price": "1.10000",
            "openTime": "2025-12-31T20:00:00Z",
            "currentUnits": "-1000",
            "unrealizedPL": "-1.0",
            "clientExtensions": {"comment": "QuantBrain|m=63834|p=2"},
            "stopLossOrder": {"price": "1.10123"},
            "takeProfitOrder": {"price": "1.08000"},
        }
        market = {
            "M5": {},
            "M15": {},
            "H4": {"candles": [{"time": "2026-01-01T00:00:00Z"}]},
            "scope": "H4",
            "quote": Quote("EUR_USD", "2026-01-01T00:00:00Z", 1.09, 1.0902),
        }

        actions, checks, changed = trader._manage_exits(
            {"trades": {}, "last_exit_h4_bar": {}}, [trade], market, (1.0, 1.0)
        )

        self.assertEqual(actions, [])
        self.assertEqual(checks[0]["status"], "HELD")
        self.assertIn("already match", checks[0]["reason"])
        self.assertTrue(changed)


if __name__ == "__main__":
    unittest.main()
