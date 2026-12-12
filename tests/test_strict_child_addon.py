"""Unit and integration tests for P1/P2 Strict-Child Slot 2 conditional add-on."""
from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from quantbrain.brokers.oanda import OandaBroker
from quantbrain.control import CONTROL_SCHEMA_VERSION, StrategyControlStore
from quantbrain.domain import OrderIntent, OrderSide, OrderType, Quote
from quantbrain.performance import _profile_from_client_order_id, _slot_from_client_order_id
from quantbrain.services.oanda_rule_based_trend import (
    OandaRuleBasedTrendTrader,
    RuleBasedOandaSettings,
    _trade_parent_id,
    _trade_slot,
)
from quantbrain.strategies.rule_based_trend import EntryOrderType, RuleBasedEntryDecision
from quantbrain.strategies.rule_based_trend_exits import SellProfitTrack
from quantbrain.strategies.rule_based_trend_presets import (
    RuleBasedAddonConfig,
    RuleBasedPairParameters,
)


class _DummyBroker:
    def __init__(self, *, allow_orders: bool = True, hedging: bool = False) -> None:
        self.config = SimpleNamespace(allow_order_submission=allow_orders)
        self._hedging = hedging
        self.open_trades: list[dict[str, Any]] = []
        self.pending_orders: list[dict[str, Any]] = []
        self.submitted: list[OrderIntent] = []
        self.closed_trades: list[str] = []
        self.cancelled_orders: list[str] = []
        self.replaced: list[tuple[str, float, float | None]] = []

    def get_open_trades(self):
        return list(self.open_trades)

    def get_pending_orders(self):
        return list(self.pending_orders)

    def get_account_summary(self):
        return {"hedgingEnabled": self._hedging}

    def get_account_instruments(self, instruments):
        return [{"name": instruments[0], "displayPrecision": 5}]

    def get_pricing_context(self, instruments):
        return {"homeConversions": [{"currency": "USD", "accountGain": "1.0", "accountLoss": "1.0"}]}

    def submit_order(self, intent: OrderIntent):
        self.submitted.append(intent)
        return SimpleNamespace(accepted=True, broker_order_id=f"ord-{len(self.submitted)}")

    def close_trade(self, trade_id: str):
        self.closed_trades.append(trade_id)
        return {"id": trade_id}

    def cancel_order(self, order_id: str):
        self.cancelled_orders.append(order_id)
        return {"id": order_id}

    def replace_trade_orders(self, trade_id: str, stop_loss: float, take_profit: float | None):
        self.replaced.append((trade_id, stop_loss, take_profit))
        return {"id": trade_id}


def _sample_decision(profile: int = 1, order_type: EntryOrderType = EntryOrderType.MARKET) -> RuleBasedEntryDecision:
    magic = 73834 if profile == 1 else 63834
    return RuleBasedEntryDecision(
        profile=profile,
        strategy_id=f"oanda_rule_profile_{profile}",
        side=OrderSide.BUY if profile == 1 else OrderSide.SELL,
        order_type=order_type,
        legacy_magic=magic,
        exit_magic_prefix=magic,
        entry_price=1.1000,
        stop_loss=1.0950 if profile == 1 else 1.1050,
        take_profit=1.1500 if profile == 1 else 1.0800,
        expiration_minutes=960 if order_type is EntryOrderType.MARKET else 4800,
        reason="test_signal",
    )


class StrictChildAddonTests(unittest.TestCase):
    def test_sell_profit_track_discount_is_scale_invariant(self) -> None:
        track_full = SellProfitTrack().observe(10.0, 1.0)
        track_half = SellProfitTrack().observe(5.0, 0.5)
        track_375 = SellProfitTrack().observe(3.75, 0.375)

        self.assertEqual(track_full.discount(8.0, 1.0), 0.2)
        self.assertEqual(track_half.discount(4.0, 0.5), 0.2)
        self.assertEqual(track_375.discount(3.0, 0.375), 0.2)
        self.assertEqual(track_half.discount(5.0, 0.5), 0.0)

    def test_control_store_migrates_v7_to_v8_and_validates_addon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strategy_control.json"
            pair = RuleBasedPairParameters()
            v7_state = {
                "schema_version": 7,
                "revision": 3,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "practice_execution_enabled": False,
                "account_assignments": {"rule_based": "acct-1"},
                "pair_profiles": {
                    "EUR_USD": {
                        "profile_1": {
                            "enabled": True,
                            "parameters": {
                                "units": 1000.0,
                                "exit_threshold_scale": 1.0,
                                "entries": asdict(pair.entries),
                                "exits": asdict(pair.exits),
                            },
                        },
                        "profile_2": {
                            "enabled": True,
                            "parameters": {
                                "units": 1000.0,
                                "exit_threshold_scale": 1.0,
                                "entries": asdict(pair.entries),
                                "exits": asdict(pair.exits),
                            },
                        },
                    }
                },
                "strategies": {
                    "profile_1": {"enabled": True, "parameters": {}},
                    "profile_2": {"enabled": True, "parameters": {}},
                    "profile_5_h3_shadow": {"enabled": False, "parameters": {"poll_seconds": 300.0}},
                },
            }
            path.write_text(json.dumps(v7_state), encoding="utf-8")
            store = StrategyControlStore(path)
            migrated = store.load()
            self.assertEqual(migrated["schema_version"], CONTROL_SCHEMA_VERSION)
            addon = migrated["pair_profiles"]["EUR_USD"]["profile_1"]["parameters"]["addon"]
            self.assertFalse(addon["enabled"])
            self.assertEqual(addon["min_h4_adx"], 25.0)
            self.assertEqual(addon["size_ratio"], 0.5)
            self.assertTrue(addon["strict_child_close_with_parent"])

            updated = store.update_pair_profile(
                "EUR_USD",
                1,
                {"parameters": {"addon": {"enabled": True, "min_h4_adx": 25.0, "size_ratio": 0.5}}},
            )
            self.assertTrue(updated["pair_profiles"]["EUR_USD"]["profile_1"]["parameters"]["addon"]["enabled"])

            with self.assertRaises(ValueError):
                store.update_pair_profile("EUR_USD", 1, {"parameters": {"addon": {"size_ratio": 1.5}}})

    def test_oanda_client_comment_and_performance_slot_parsing(self) -> None:
        intent_s1 = OrderIntent(
            strategy_id="oanda_rule_profile_1",
            instrument="EUR_USD",
            side=OrderSide.BUY,
            units=1000.0,
            stop_loss=1.095,
            take_profit=1.15,
            client_order_id="qb-rbt-eurusd-p1-202612110200",
            metadata={"legacy_magic": 73834, "profile": 1, "slot": 1},
        )
        intent_s2 = OrderIntent(
            strategy_id="oanda_rule_profile_1",
            instrument="EUR_USD",
            side=OrderSide.BUY,
            units=500.0,
            stop_loss=1.095,
            take_profit=1.15,
            client_order_id="qb-rbt-eurusd-p1-s2-202612110600",
            metadata={"legacy_magic": 73834, "profile": 1, "slot": 2, "parent_trade_id": "T100"},
        )
        c1 = OandaBroker._client_comment(intent_s1)
        c2 = OandaBroker._client_comment(intent_s2)
        self.assertEqual(c1, "QuantBrain|m=73834|p=1")
        self.assertEqual(c2, "QuantBrain|m=73834|p=1|s=2|parent=T100")

        trade_s2 = {"id": "T200", "clientExtensions": {"id": f"{intent_s2.client_order_id}-trade", "comment": c2}}
        self.assertEqual(_trade_slot(trade_s2), 2)
        self.assertEqual(_trade_parent_id(trade_s2), "T100")
        self.assertEqual(_profile_from_client_order_id(intent_s2.client_order_id), 1)
        self.assertEqual(_slot_from_client_order_id(intent_s2.client_order_id), 2)
        self.assertEqual(_slot_from_client_order_id(intent_s1.client_order_id), 1)

    def test_slot2_eligibility_gating_and_submission(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broker = _DummyBroker(allow_orders=True, hedging=False)
            settings = RuleBasedOandaSettings(
                instrument="EUR_USD",
                units=1000.0,
                state_path=Path(tmp) / "state.json",
                namespace_instrument_client_ids=True,
            )
            params = RuleBasedPairParameters(
                instrument="EUR_USD",
                profile_1_addon=RuleBasedAddonConfig(enabled=True, min_h4_adx=25.0, size_ratio=0.5, exit_scale_ratio=0.5),
            )
            trader = OandaRuleBasedTrendTrader(broker, settings, params)
            state = trader.store.load()

            slot1_trade = {
                "id": "T100",
                "instrument": "EUR_USD",
                "currentUnits": "1000",
                "openTime": "2026-12-10T02:00:00Z",
                "clientExtensions": {"id": "qb-rbt-eurusd-p1-202612100200-trade", "comment": "QuantBrain|m=73834|p=1"},
            }
            h4_bar = "2026-12-10T06:00:00Z"
            d1 = _sample_decision(profile=1)
            d2 = _sample_decision(profile=2)

            # ADX < 25 blocks Slot 2
            slot, parent, reason = trader._resolve_entry_slot(d1, h4_bar, 24.0, [slot1_trade], [], state)
            self.assertEqual(reason, "addon_adx_below_threshold")

            # Opposite direction blocked
            slot, parent, reason = trader._resolve_entry_slot(d2, h4_bar, 30.0, [slot1_trade], [], state)
            self.assertIsNotNone(reason)

            # Same H4 bar as Slot 1 open blocked
            slot, parent, reason = trader._resolve_entry_slot(d1, "2026-12-10T02:00:00Z", 30.0, [slot1_trade], [], state)
            self.assertIsNotNone(reason)

            # Valid Slot 2 (same direction, ADX >= 25, later H4 bar, no pending)
            slot, parent, reason = trader._resolve_entry_slot(d1, h4_bar, 27.5, [slot1_trade], [], state)
            self.assertIsNone(reason)
            self.assertEqual(slot, 2)
            self.assertEqual(parent, "T100")

            action = trader._submit_entry(d1, h4_bar, slot=slot, parent_trade_id=parent)
            self.assertEqual(action["slot"], 2)
            self.assertEqual(action["units"], 500.0)
            self.assertEqual(action["parent_trade_id"], "T100")
            self.assertIn("-s2-", action["client_order_id"])
            self.assertEqual(broker.submitted[-1].units, 500.0)
            self.assertEqual(broker.submitted[-1].metadata["parent_trade_id"], "T100")

    def test_strict_child_orphan_reconciliation_closes_slot2_and_cancels_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broker = _DummyBroker(allow_orders=True, hedging=False)
            settings = RuleBasedOandaSettings(
                instrument="EUR_USD",
                units=1000.0,
                state_path=Path(tmp) / "state.json",
            )
            params = RuleBasedPairParameters(
                instrument="EUR_USD",
                profile_1_addon=RuleBasedAddonConfig(enabled=True),
                profile_2_addon=RuleBasedAddonConfig(enabled=True),
            )
            trader = OandaRuleBasedTrendTrader(broker, settings, params)
            state = trader.store.load()

            # Slot 1 (T100) is GONE (hit broker SL/TP), leaving orphaned Slot 2 trade (T200) and pending Slot 2 LIMIT (O300)
            orphan_trade = {
                "id": "T200",
                "instrument": "EUR_USD",
                "currentUnits": "500",
                "openTime": "2026-12-10T06:00:00Z",
                "clientExtensions": {
                    "id": "qb-rbt-eurusd-p1-s2-202612100600-trade",
                    "comment": "QuantBrain|m=73834|p=1|s=2|parent=T100",
                },
            }
            orphan_limit = {
                "id": "O300",
                "instrument": "EUR_USD",
                "createTime": "2026-12-10T06:00:00Z",
                "clientExtensions": {
                    "id": "qb-rbt-eurusd-p2-s2-202612100600",
                    "comment": "QuantBrain|m=63834|p=2|s=2|parent=T101",
                },
            }
            h4_bar = "2026-12-10T10:00:00Z"
            actions, rem_trades, rem_orders, changed = trader._reconcile_orphan_slot2(
                state, [orphan_trade], [orphan_limit], h4_bar
            )
            self.assertTrue(changed)
            self.assertEqual(broker.closed_trades, ["T200"])
            self.assertEqual(broker.cancelled_orders, ["O300"])
            self.assertEqual(rem_trades, [])
            self.assertEqual(rem_orders, [])
            self.assertEqual(len(actions), 2)
            # Slot 1 cooldown must remain untouched!
            self.assertEqual(state["last_exit_h4_bar"], {})
            self.assertEqual(state["slot2_last_activity_h4_bar"]["73834"], h4_bar)

    def test_hedging_enabled_blocks_third_trade_and_opposite_hedge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broker = _DummyBroker(allow_orders=True, hedging=True)
            settings = RuleBasedOandaSettings(
                instrument="EUR_USD",
                units=1000.0,
                state_path=Path(tmp) / "state.json",
            )
            params = RuleBasedPairParameters(
                instrument="EUR_USD",
                profile_1_addon=RuleBasedAddonConfig(enabled=True),
                profile_2_addon=RuleBasedAddonConfig(enabled=False),
            )
            trader = OandaRuleBasedTrendTrader(broker, settings, params)
            state = trader.store.load()

            slot1_trade = {
                "id": "T100",
                "instrument": "EUR_USD",
                "currentUnits": "1000",
                "openTime": "2026-12-10T02:00:00.123456789Z",
                "clientExtensions": {"id": "qb-rbt-eurusd-p1-202612100200-trade", "comment": "QuantBrain|m=73834|p=1"},
            }
            slot2_trade = {
                "id": "T200",
                "instrument": "EUR_USD",
                "currentUnits": "500",
                "openTime": "2026-12-10T06:00:00.123456789Z",
                "clientExtensions": {
                    "id": "qb-rbt-eurusd-p1-s2-202612100600-trade",
                    "comment": "QuantBrain|m=73834|p=1|s=2|parent=T100",
                },
            }
            later_h4 = "2026-12-10T10:00:00Z"
            d1 = _sample_decision(profile=1)
            d2 = _sample_decision(profile=2)

            # With Slot 1 + Slot 2 open on hedging=True, neither a 3rd P1 nor opposite P2 hedge is permitted.
            _, _, r_p1 = trader._resolve_entry_slot(d1, later_h4, 30.0, [slot1_trade, slot2_trade], [], state)
            _, _, r_p2 = trader._resolve_entry_slot(d2, later_h4, 30.0, [slot1_trade, slot2_trade], [], state)
            self.assertEqual(r_p1, "frequency_or_existing_exposure_safeguard")
            self.assertEqual(r_p2, "frequency_or_existing_exposure_safeguard")

            # Even with only Slot 1 open and P2 addon disabled, opposite P2 hedge is still blocked.
            _, _, r_p2_only_s1 = trader._resolve_entry_slot(d2, later_h4, 30.0, [slot1_trade], [], state)
            self.assertEqual(r_p2_only_s1, "frequency_or_existing_exposure_safeguard")

    def test_fractional_second_open_time_blocks_same_h4_bar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broker = _DummyBroker(allow_orders=True, hedging=False)
            settings = RuleBasedOandaSettings(
                instrument="EUR_USD",
                units=1000.0,
                state_path=Path(tmp) / "state.json",
            )
            params = RuleBasedPairParameters(
                instrument="EUR_USD",
                profile_1_addon=RuleBasedAddonConfig(enabled=True, min_h4_adx=25.0),
            )
            trader = OandaRuleBasedTrendTrader(broker, settings, params)
            state = trader.store.load()

            # LIMIT/market fill timestamp has fractional nanoseconds within the 06:00 H4 bar,
            # while h4_bar has no fractional seconds.
            slot1_trade = {
                "id": "T100",
                "instrument": "EUR_USD",
                "currentUnits": "1000",
                "openTime": "2026-12-10T06:00:00.123456789Z",
                "clientExtensions": {"id": "qb-rbt-eurusd-p1-202612100200-trade", "comment": "QuantBrain|m=73834|p=1"},
            }
            d1 = _sample_decision(profile=1)
            _, _, reason = trader._resolve_entry_slot(d1, "2026-12-10T06:00:00Z", 30.0, [slot1_trade], [], state)
            self.assertEqual(reason, "frequency_or_existing_exposure_safeguard")


if __name__ == "__main__":
    unittest.main()
