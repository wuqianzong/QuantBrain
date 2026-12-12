"""OANDA runtime for the legacy Profile 1/2 entries and shared trend exits.

The strategy calculations are broker-neutral.  This module owns OANDA data,
identity, order lifecycle, persistent crossover/profit state, and dry-run
safety.  It intentionally preserves the MetaTrader H4 frequency clock and
legacy USD-profit thresholds.
"""

from __future__ import annotations

import argparse
import bisect
import json
import logging
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from quantbrain.brokers.oanda import OandaBroker, OandaConfig
from quantbrain.domain import Candle, OrderIntent, OrderSide, OrderType, Quote
from quantbrain.fileio import replace_file
from quantbrain.market.snapshots import QuantBrainSnapshotBuilder
from quantbrain.observability import configure_logging, log_event, logging_settings_from_environment
from quantbrain.strategies.rule_based_trend import (
    MacdCross,
    RuleBasedEntryDecision,
    RuleBasedTrendConfig,
    RuleBasedTrendContext,
    RuleBasedTrendEntries,
    current_macd_cross,
    infer_recent_trend,
    select_legacy_scope,
)
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    RuleBasedExitConfig,
    SellProfitTrack,
    UptrendExitFamily,
)
from quantbrain.strategies.rule_based_trend_presets import (
    RuleBasedAddonConfig,
    RuleBasedPairParameters,
)


LOGGER = logging.getLogger("quantbrain.oanda_rule_based_trend")
STATE_VERSION = 1
STRATEGY_TAGS = {1: "oanda_rule_profile_1", 2: "oanda_rule_profile_2"}
MAGIC_TO_PROFILE = {73834: 1, 63834: 2}


class RuleBasedBroker(Protocol):
    config: Any

    def get_candles(self, instrument: str, granularity: str, count: int, price: str = "M") -> Sequence[Candle]: ...
    def get_quote(self, instrument: str) -> Quote: ...
    def get_open_trades(self) -> list[Mapping[str, Any]]: ...
    def get_pending_orders(self) -> list[Mapping[str, Any]]: ...
    def get_pricing_context(self, instruments: Sequence[str]) -> Mapping[str, Any]: ...
    def get_account_instruments(self, instruments: Sequence[str]) -> list[Mapping[str, Any]]: ...
    def get_account_summary(self) -> Mapping[str, Any]: ...
    def submit_order(self, intent: OrderIntent): ...
    def replace_trade_orders(self, trade_id: str, stop_loss: float, take_profit: float | None): ...
    def close_trade(self, trade_id: str): ...
    def cancel_order(self, order_id: str): ...


@dataclass(frozen=True)
class RuleBasedOandaSettings:
    instrument: str = "EUR_USD"
    units: float = 1000.0
    exit_threshold_scale: float = 1.0
    candle_count: int = 1500
    candle_price: str = "B"
    poll_seconds: float = 60.0
    state_path: Path = Path("logs/oanda_rule_based_state.json")
    enabled_profiles: tuple[int, ...] = (1, 2)
    profile_1_units: float | None = None
    profile_2_units: float | None = None
    profile_1_exit_threshold_scale: float | None = None
    profile_2_exit_threshold_scale: float | None = None
    namespace_instrument_client_ids: bool = False
    entry_submission_enabled: bool = True
    maximum_order_units: float | None = None

    def __post_init__(self) -> None:
        if not self.instrument or self.units <= 0 or self.exit_threshold_scale <= 0:
            raise ValueError("instrument, units, and exit threshold scale must be positive")
        if self.candle_count < 260 or self.candle_count > 5000:
            raise ValueError("candle_count must be between 260 and 5000")
        if self.candle_price not in {"M", "B", "A"}:
            raise ValueError("candle_price must be M, B, or A")
        if self.poll_seconds <= 0:
            raise ValueError("poll_seconds must be positive")
        if self.maximum_order_units is not None and self.maximum_order_units <= 0:
            raise ValueError("maximum_order_units must be positive when configured")
        if len(set(self.enabled_profiles)) != len(self.enabled_profiles) or any(
            profile not in {1, 2} for profile in self.enabled_profiles
        ):
            raise ValueError("enabled_profiles may contain only Profile 1 and Profile 2")
        for name, value in (
            ("profile_1_units", self.profile_1_units),
            ("profile_2_units", self.profile_2_units),
        ):
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be positive")
        for name, value in (
            ("profile_1_exit_threshold_scale", self.profile_1_exit_threshold_scale),
            ("profile_2_exit_threshold_scale", self.profile_2_exit_threshold_scale),
        ):
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be positive")

    def units_for_profile(self, profile: int) -> float:
        override = self.profile_1_units if profile == 1 else self.profile_2_units
        return float(self.units if override is None else override)

    def exit_scale_for_profile(self, profile: int) -> float:
        override = (
            self.profile_1_exit_threshold_scale
            if profile == 1
            else self.profile_2_exit_threshold_scale
        )
        return float(self.exit_threshold_scale if override is None else override)


class RuleBasedStateStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "schema_version": STATE_VERSION,
                "macd_cross": {"M5": MacdCross.UNCERTAIN.value, "M15": MacdCross.UNCERTAIN.value},
                "trades": {},
                "last_exit_h4_bar": {},
                "slot2_last_activity_h4_bar": {},
            }
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != STATE_VERSION:
            raise ValueError("unsupported rule-based state schema")
        payload.setdefault("slot2_last_activity_h4_bar", {})
        return payload

    def save(self, payload: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        replace_file(temporary, self.path)


class OandaRuleBasedTrendTrader:
    def __init__(
        self,
        broker: RuleBasedBroker,
        settings: RuleBasedOandaSettings | None = None,
        parameters: RuleBasedPairParameters | None = None,
    ) -> None:
        self.broker = broker
        self.settings = settings or RuleBasedOandaSettings()
        self.parameters = parameters or RuleBasedPairParameters(
            instrument=self.settings.instrument,
            enabled_profiles=self.settings.enabled_profiles,
            profile_1_units=self.settings.units_for_profile(1),
            profile_2_units=self.settings.units_for_profile(2),
            profile_1_exit_threshold_scale=self.settings.exit_scale_for_profile(1),
            profile_2_exit_threshold_scale=self.settings.exit_scale_for_profile(2),
            candle_count=self.settings.candle_count,
            candle_price=self.settings.candle_price,
        )
        if self.parameters.instrument != self.settings.instrument:
            raise ValueError("pair parameters and runtime settings must use the same instrument")
        self.builder = QuantBrainSnapshotBuilder(parameters=self.parameters.snapshots)
        self.entries = RuleBasedTrendEntries(self.parameters.entries)
        self.entry_engines = {
            1: RuleBasedTrendEntries(self.parameters.entries),
            2: RuleBasedTrendEntries(self.parameters.entries),
        }
        self.exit_configs = {
            1: self.parameters.exits,
            2: self.parameters.exits,
        }
        self.addon_configs = {
            1: self.parameters.profile_1_addon,
            2: self.parameters.profile_2_addon,
        }
        self.uptrend_exit = UptrendExitFamily()
        self.downtrend_exit = DowntrendExitFamily()
        self.store = RuleBasedStateStore(self.settings.state_path)
        self._display_precision: int | None = None
        self._hedging_enabled: bool | None = None

    def configure_profile_parameters(
        self,
        profile: int,
        *,
        entry_parameters: Mapping[str, Any],
        exit_parameters: Mapping[str, Any],
        addon_parameters: Mapping[str, Any] | None = None,
    ) -> None:
        if profile not in {1, 2}:
            raise ValueError("profile must be 1 or 2")
        entry_config = RuleBasedTrendConfig(**entry_parameters)
        exit_config = RuleBasedExitConfig(**exit_parameters)
        self.entry_engines[profile] = RuleBasedTrendEntries(entry_config)
        self.exit_configs[profile] = exit_config
        if addon_parameters is not None:
            self.addon_configs[profile] = RuleBasedAddonConfig(**addon_parameters)

    def apply_profile_controls(
        self,
        enabled_profiles: tuple[int, ...],
    ) -> None:
        """Apply portfolio-wide entry switches without changing pair parameters."""
        self.settings = replace(self.settings, enabled_profiles=enabled_profiles)

    def apply_pair_sizing(
        self,
        profile_1_units: float,
        profile_2_units: float,
        profile_1_exit_threshold_scale: float,
        profile_2_exit_threshold_scale: float,
    ) -> None:
        """Apply this pair's sizing and exit calibration."""
        self.settings = replace(
            self.settings,
            profile_1_units=profile_1_units,
            profile_2_units=profile_2_units,
            profile_1_exit_threshold_scale=profile_1_exit_threshold_scale,
            profile_2_exit_threshold_scale=profile_2_exit_threshold_scale,
        )

    def run_once(self) -> Mapping[str, Any]:
        cycle_id = uuid.uuid4().hex
        market = self._market_context()
        state = self.store.load()
        state_changed = False
        actions: list[dict[str, Any]] = []
        entry_results: dict[str, dict[str, Any]] = {
            "profile_1": {"status": "ENTRY_DISABLED"},
            "profile_2": {"status": "ENTRY_DISABLED"},
        }

        completed_m5_bar = market["M5"]["candles"][-1]["time"]
        evaluate_strategy = state.get("last_evaluated_m5_bar") != completed_m5_bar

        if evaluate_strategy:
            for timeframe, snapshot in (("M5", market["M5"]), ("M15", market["M15"])):
                previous = MacdCross(state["macd_cross"].get(timeframe, MacdCross.UNCERTAIN.value))
                lookback = (
                    self.parameters.trade_macd_lookback
                    if timeframe == "M5"
                    else self.parameters.compared_macd_lookback
                )
                updated = current_macd_cross(
                    snapshot,
                    previous,
                    processed_candle_lookback=lookback,
                    shift=self.parameters.macd_shift,
                )
                if updated is not previous:
                    state["macd_cross"][timeframe] = updated.value
                    state_changed = True

        open_trades = self.broker.get_open_trades()
        pending_orders = self.broker.get_pending_orders()
        h4_bar = market["frequency_h4_bar"]
        disabled_actions = self._cancel_disabled_pending_orders(pending_orders)
        actions.extend(disabled_actions)
        cancelled_ids = {item["order_id"] for item in disabled_actions}
        pending_orders = [
            item for item in pending_orders if str(item.get("id")) not in cancelled_ids
        ]
        orphan_actions, open_trades, pending_orders, orphan_changed = self._reconcile_orphan_slot2(
            state, open_trades, pending_orders, h4_bar
        )
        actions.extend(orphan_actions)
        state_changed = state_changed or orphan_changed

        exit_checks: list[dict[str, Any]] = []
        if evaluate_strategy:
            conversion = self._usd_to_home_conversion()
            exit_actions, exit_checks, exits_changed = self._manage_exits(
                state, open_trades, market, conversion
            )
            actions.extend(exit_actions)
            state_changed = state_changed or exits_changed
            closed_trade_ids = {
                str(item["trade_id"])
                for item in exit_actions
                if item.get("kind") == "EXIT_CLOSE" and item.get("trade_id") is not None
            }
            closed_slot1_ids = {
                str(item["trade_id"])
                for item in exit_actions
                if item.get("kind") == "EXIT_CLOSE"
                and item.get("trade_id") is not None
                and int(item.get("slot", 1)) == 1
            }
            if closed_trade_ids:
                open_trades = [
                    item for item in open_trades if str(item.get("id")) not in closed_trade_ids
                ]
            if closed_slot1_ids:
                post_orphan_actions, open_trades, pending_orders, post_changed = (
                    self._reconcile_orphan_slot2(state, open_trades, pending_orders, h4_bar)
                )
                actions.extend(post_orphan_actions)
                state_changed = state_changed or post_changed

        context = RuleBasedTrendContext(
            trade=market["M5"],
            compared=market["M15"],
            scope=market[market["scope"]],
            trend=market["H4"],
            recent_trend=infer_recent_trend(market["M5"]),
            trade_macd_cross=MacdCross(state["macd_cross"]["M5"]),
            compared_macd_cross=MacdCross(state["macd_cross"]["M15"]),
        )
        quote = market["quote"]
        h4_adx = float(market["H4"]["adx_main"][-1])
        for profile, evaluator in (
            (1, self.entry_engines[1].profile1),
            (2, self.entry_engines[2].profile2),
        ):
            if profile not in self.settings.enabled_profiles:
                continue
            if not evaluate_strategy:
                entry_results[f"profile_{profile}"] = {
                    "status": "WAITING_FOR_NEW_COMPLETED_M5"
                }
                continue
            decision = evaluator(context, quote)
            key = f"profile_{profile}"
            if decision is None:
                entry_results[key] = {"status": "CRITERIA_NOT_MET"}
                continue
            slot, parent_trade_id, block_reason = self._resolve_entry_slot(
                decision, h4_bar, h4_adx, open_trades, pending_orders, state
            )
            if block_reason is not None:
                entry_results[key] = {
                    "status": "ENTRY_BLOCKED",
                    "reason": block_reason,
                    "side": decision.side.value,
                }
                continue
            action = self._submit_entry(
                decision, h4_bar, slot=slot, parent_trade_id=parent_trade_id
            )
            actions.append(action)
            if action.get("execution_block_reason"):
                entry_results[key] = {
                    "status": "ENTRY_BLOCKED",
                    "reason": action["execution_block_reason"],
                    "side": decision.side.value,
                    "slot": slot,
                }
                continue
            if not action.get("dry_run", False):
                state["slot2_last_activity_h4_bar"][str(decision.legacy_magic)] = h4_bar
                state_changed = True
            entry_results[key] = {
                "status": "ENTRY_ACTION_CREATED",
                "side": decision.side.value,
                "order_type": decision.order_type.value,
                "slot": slot,
                "parent_trade_id": parent_trade_id,
                "dry_run": bool(action.get("dry_run", False)),
                "accepted": action.get("accepted"),
            }

        if evaluate_strategy:
            state["last_evaluated_m5_bar"] = completed_m5_bar
            state_changed = True
        if state_changed:
            self.store.save(state)
        result = {
            "cycle_id": cycle_id,
            "scope": market["scope"],
            "enabled_profiles": list(self.settings.enabled_profiles),
            "instrument": self.settings.instrument,
            "quote_time": quote.time,
            "strategy_clock": {
                "completed_m5_bar": completed_m5_bar,
                "completed_m15_bar": market["M15"]["candles"][-1]["time"],
                "completed_scope_bar": market[market["scope"]]["candles"][-1]["time"],
                "completed_h4_bar": market["H4"]["candles"][-1]["time"],
                "frequency_h4_bar": h4_bar,
                "evaluated": evaluate_strategy,
            },
            "entry_results": entry_results,
            "risk_management": {
                "open_positions_checked": sum(
                    1
                    for item in open_trades
                    if self._is_current_instrument(item) and _trade_identity(item) is not None
                ),
                "pending_entries_observed": sum(
                    1
                    for item in pending_orders
                    if self._is_current_instrument(item) and _trade_identity(item) is not None
                ),
                "exit_actions_created": sum(
                    1 for item in actions if str(item.get("kind", "")).startswith("EXIT_")
                ),
                "pending_cancellations": sum(
                    1 for item in actions if item.get("kind") == "PENDING_CANCEL"
                ),
            },
            "exit_checks": exit_checks,
            "actions": actions,
        }
        log_event(LOGGER, logging.INFO, "rule_based.cycle.completed", **result)
        return result

    def _cancel_disabled_pending_orders(
        self, pending_orders: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        actions: list[dict[str, Any]] = []
        for order in pending_orders:
            if not self._is_current_instrument(order):
                continue
            identity = _trade_identity(order)
            if identity is None:
                continue
            order_id, magic = identity
            profile = _profile_for_magic(magic)
            if profile is None:
                continue
            if profile in self.settings.enabled_profiles:
                continue
            action = {
                "kind": "PENDING_CANCEL",
                "order_id": order_id,
                "profile": profile,
                "instrument": self.settings.instrument,
                "reason": "strategy_entries_disabled",
            }
            if self.broker.config.allow_order_submission:
                self.broker.cancel_order(order_id)
                action["cancelled"] = True
            else:
                action["dry_run"] = True
            log_event(
                LOGGER,
                logging.INFO,
                "exit_management.pending_cancel",
                order_id=order_id,
                magic=magic,
                profile=profile,
                reason="strategy_entries_disabled",
                dry_run=bool(action.get("dry_run", False)),
            )
            actions.append(action)
        return actions

    def _market_context(self) -> dict[str, Any]:
        received = {
            timeframe: list(self.broker.get_candles(
                self.settings.instrument, timeframe, self.settings.candle_count, self.settings.candle_price
            ))
            for timeframe in ("M5", "M15", "M30", "H4")
        }
        candles = {
            timeframe: [candle for candle in series if candle.complete]
            for timeframe, series in received.items()
        }
        minimum = self.parameters.snapshots.minimum_candle_count
        for timeframe, series in candles.items():
            if len(series) < minimum:
                raise ValueError(
                    f"insufficient completed {timeframe} candles: {len(series)} < {minimum}"
                )
        scope = select_legacy_scope(
            candles["M30"],
            candles["H4"],
            shift=self.parameters.entries.scope_shift,
            periods=self.parameters.entries.scope_ma_periods,
        )
        snapshots = {timeframe: self.builder.build(series, timeframe) for timeframe, series in candles.items()}
        return {
            **snapshots,
            "scope": scope,
            "quote": self.broker.get_quote(self.settings.instrument),
            "frequency_h4_bar": received["H4"][-1].time,
            "h4_clock_candles": [
                candle.as_quantbrain_dict() for candle in received["H4"]
            ],
        }

    def _reconcile_orphan_slot2(
        self,
        state: dict[str, Any],
        open_trades: Sequence[Mapping[str, Any]],
        pending_orders: Sequence[Mapping[str, Any]],
        h4_bar: str,
    ) -> tuple[list[dict[str, Any]], list[Mapping[str, Any]], list[Mapping[str, Any]], bool]:
        """Enforce strict-child lifecycle: close orphaned Slot 2 trades and cancel orphaned Slot 2 pending orders."""
        actions: list[dict[str, Any]] = []
        changed = False
        slot1_ids: set[str] = set()
        for trade in open_trades:
            if not self._is_current_instrument(trade):
                continue
            identity = _trade_identity(trade)
            if identity is not None and _trade_slot(trade) == 1:
                slot1_ids.add(identity[0])

        remaining_trades: list[Mapping[str, Any]] = []
        for trade in open_trades:
            if not self._is_current_instrument(trade):
                remaining_trades.append(trade)
                continue
            identity = _trade_identity(trade)
            if identity is None or _trade_slot(trade) != 2:
                remaining_trades.append(trade)
                continue
            trade_id, magic = identity
            profile = _profile_for_magic(magic)
            if profile is None or not self.addon_configs[profile].strict_child_close_with_parent:
                remaining_trades.append(trade)
                continue
            parent_id = _trade_parent_id(trade) or state["trades"].get(trade_id, {}).get("parent_trade_id")
            if slot1_ids and (parent_id is None or parent_id in slot1_ids):
                remaining_trades.append(trade)
                continue
            action = {
                "kind": "EXIT_CLOSE",
                "trade_id": trade_id,
                "instrument": self.settings.instrument,
                "profile": profile,
                "slot": 2,
                "parent_trade_id": parent_id,
                "reason": "parent_slot1_closed",
                "stop_loss": None,
                "take_profit": None,
            }
            if self.broker.config.allow_order_submission:
                self.broker.close_trade(trade_id)
                state["slot2_last_activity_h4_bar"][str(magic)] = h4_bar
                state["trades"].pop(trade_id, None)
                changed = True
            else:
                action["dry_run"] = True
            log_event(
                LOGGER,
                logging.INFO,
                "exit_management.action",
                trade_id=trade_id,
                magic=magic,
                profile=profile,
                slot=2,
                parent_trade_id=parent_id,
                instrument=self.settings.instrument,
                kind="EXIT_CLOSE",
                reason="parent_slot1_closed",
                dry_run=bool(action.get("dry_run", False)),
            )
            actions.append(action)

        remaining_orders: list[Mapping[str, Any]] = []
        for order in pending_orders:
            if not self._is_current_instrument(order):
                remaining_orders.append(order)
                continue
            identity = _trade_identity(order)
            if identity is None or _trade_slot(order) != 2:
                remaining_orders.append(order)
                continue
            order_id, magic = identity
            profile = _profile_for_magic(magic)
            if profile is None or not self.addon_configs[profile].cancel_pending_on_parent_close:
                remaining_orders.append(order)
                continue
            parent_id = _trade_parent_id(order)
            if slot1_ids and (parent_id is None or parent_id in slot1_ids):
                remaining_orders.append(order)
                continue
            action = {
                "kind": "PENDING_CANCEL",
                "order_id": order_id,
                "profile": profile,
                "slot": 2,
                "parent_trade_id": parent_id,
                "instrument": self.settings.instrument,
                "reason": "parent_slot1_closed",
            }
            if self.broker.config.allow_order_submission:
                self.broker.cancel_order(order_id)
                action["cancelled"] = True
            else:
                action["dry_run"] = True
            log_event(
                LOGGER,
                logging.INFO,
                "exit_management.pending_cancel",
                order_id=order_id,
                magic=magic,
                profile=profile,
                slot=2,
                parent_trade_id=parent_id,
                reason="parent_slot1_closed",
                dry_run=bool(action.get("dry_run", False)),
            )
            actions.append(action)

        return actions, remaining_trades, remaining_orders, changed

    def _manage_exits(
        self,
        state: dict[str, Any],
        open_trades: Sequence[Mapping[str, Any]],
        market: Mapping[str, Any],
        usd_to_home: tuple[float, float],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        actions: list[dict[str, Any]] = []
        checks: list[dict[str, Any]] = []
        changed = False
        active_ids: set[str] = set()
        closed_slot1_ids: set[str] = set()
        quote: Quote = market["quote"]
        h4_bar = market.get("frequency_h4_bar", market["H4"]["candles"][-1]["time"])
        ordered_trades = sorted(open_trades, key=lambda item: _trade_slot(item))
        for trade in ordered_trades:
            if not self._is_current_instrument(trade):
                continue
            identity = _trade_identity(trade)
            if identity is None:
                continue
            trade_id, magic = identity
            profile = _profile_for_magic(magic)
            if profile is None:
                continue
            slot = _trade_slot(trade)
            parent_id = _trade_parent_id(trade)
            active_ids.add(trade_id)
            if trade_id not in state["trades"]:
                addon_cfg = self.addon_configs[profile]
                state["trades"][trade_id] = {
                    "legacy_magic": magic,
                    "max_profit": 0.0,
                    "max_loss": 0.0,
                    "slot": slot,
                    "parent_trade_id": parent_id,
                    "exit_scale_ratio": addon_cfg.exit_scale_ratio if slot == 2 else 1.0,
                }
                changed = True
            stored = state["trades"][trade_id]
            stored.setdefault("slot", slot)
            stored.setdefault("parent_trade_id", parent_id)
            if slot == 2:
                stored.setdefault("exit_scale_ratio", self.addon_configs[profile].exit_scale_ratio)
            else:
                stored.setdefault("exit_scale_ratio", 1.0)
            current_units = float(trade.get("currentUnits", 0.0))
            side = OrderSide.BUY if current_units > 0 else OrderSide.SELL
            profit_home = float(trade.get("unrealizedPL", 0.0))
            if (
                slot == 2
                and self.addon_configs[profile].strict_child_close_with_parent
                and closed_slot1_ids
                and (stored.get("parent_trade_id") is None or stored.get("parent_trade_id") in closed_slot1_ids)
            ):
                action = {
                    "kind": "EXIT_CLOSE",
                    "trade_id": trade_id,
                    "instrument": self.settings.instrument,
                    "profile": profile,
                    "slot": 2,
                    "parent_trade_id": stored.get("parent_trade_id"),
                    "reason": "parent_slot1_closed",
                    "stop_loss": None,
                    "take_profit": None,
                }
                if self.broker.config.allow_order_submission:
                    self.broker.close_trade(trade_id)
                    state["slot2_last_activity_h4_bar"][str(magic)] = h4_bar
                    state["trades"].pop(trade_id, None)
                    changed = True
                else:
                    action["dry_run"] = True
                actions.append(action)
                checks.append(
                    {
                        "trade_id": trade_id,
                        "instrument": self.settings.instrument,
                        "profile": profile,
                        "slot": 2,
                        "side": side.value,
                        "status": "EXIT_CLOSE",
                        "reason": "parent_slot1_closed",
                        "unrealized_profit": profit_home,
                        "stop_loss": None,
                        "take_profit": None,
                    }
                )
                continue
            gain_conversion, loss_conversion = usd_to_home
            profit_usd = profit_home / (gain_conversion if profit_home >= 0 else loss_conversion)
            position = ManagedPosition(
                position_id=trade_id,
                instrument=str(trade.get("instrument", self.settings.instrument)),
                side=side,
                legacy_magic=magic,
                entry_price=float(trade["price"]),
                current_price=quote.bid,  # The MQL5 rule uses SYMBOL_BID for both sides.
                profit_account_currency=profit_usd,
                stop_loss=_dependent_price(trade, "stopLossOrder"),
                take_profit=_dependent_price(trade, "takeProfitOrder"),
                h4_bars_open=_h4_bars_open(
                    str(trade["openTime"]),
                    market.get("h4_clock_candles", market["H4"]["candles"]),
                ),
            )
            exit_scale_ratio = float(stored.get("exit_scale_ratio", 1.0))
            context = ExitFamilyContext(
                market["M5"],
                market["M15"],
                market[market["scope"]],
                market["H4"],
                self.settings.exit_scale_for_profile(profile) * exit_scale_ratio,
                config=self.exit_configs[profile],
            )
            if profile == 1:
                decision = self.uptrend_exit.evaluate(position, context)
            else:
                track = SellProfitTrack(float(stored["max_profit"]), float(stored["max_loss"]))
                decision, track = self.downtrend_exit.evaluate(position, context, track)
                if (stored["max_profit"], stored["max_loss"]) != (track.maximum_profit_units, track.maximum_loss_units):
                    stored["max_profit"] = track.maximum_profit_units
                    stored["max_loss"] = track.maximum_loss_units
                    changed = True
            if decision is None:
                check = {
                    "trade_id": trade_id,
                    "instrument": self.settings.instrument,
                    "profile": profile,
                    "side": side.value,
                    "status": "HELD",
                    "reason": "No exit trigger; existing protection retained",
                    "unrealized_profit": profit_home,
                    "stop_loss": position.stop_loss,
                    "take_profit": position.take_profit,
                }
                checks.append(check)
                log_event(LOGGER, logging.INFO, "exit_management.checked", **check)
                continue
            rounded_stop = self._round_price(decision.stop_loss)
            rounded_target = self._round_price(decision.take_profit)
            if (
                not decision.close_immediately
                and self._round_price(position.stop_loss) == rounded_stop
                and self._round_price(position.take_profit) == rounded_target
            ):
                check = {
                    "trade_id": trade_id,
                    "instrument": self.settings.instrument,
                    "profile": profile,
                    "side": side.value,
                    "status": "HELD",
                    "reason": f"{decision.reason}; protective orders already match",
                    "unrealized_profit": profit_home,
                    "stop_loss": rounded_stop,
                    "take_profit": rounded_target,
                }
                checks.append(check)
                log_event(LOGGER, logging.INFO, "exit_management.checked", **check)
                continue
            action = {
                "kind": "EXIT_CLOSE" if decision.close_immediately else "EXIT_REPLACE",
                "trade_id": trade_id,
                "instrument": self.settings.instrument,
                "slot": slot,
                "reason": decision.reason,
                "stop_loss": rounded_stop,
                "take_profit": rounded_target,
            }
            if self.broker.config.allow_order_submission:
                if decision.close_immediately:
                    self.broker.close_trade(trade_id)
                    if slot == 2:
                        state["slot2_last_activity_h4_bar"][str(magic)] = h4_bar
                    else:
                        state["last_exit_h4_bar"][str(magic)] = h4_bar
                        state["slot2_last_activity_h4_bar"][str(magic)] = h4_bar
                        closed_slot1_ids.add(trade_id)
                    changed = True
                else:
                    self.broker.replace_trade_orders(
                        trade_id,
                        rounded_stop,
                        rounded_target,
                    )
            else:
                action["dry_run"] = True
                if decision.close_immediately and slot == 1:
                    closed_slot1_ids.add(trade_id)
            log_event(
                LOGGER,
                logging.INFO,
                "exit_management.action",
                trade_id=trade_id,
                magic=magic,
                profile=profile,
                instrument=position.instrument,
                side=side.value,
                entry_price=position.entry_price,
                current_price=position.current_price,
                kind=action["kind"],
                reason=decision.reason,
                previous_stop_loss=position.stop_loss,
                stop_loss=decision.stop_loss,
                take_profit=decision.take_profit,
                dry_run=bool(action.get("dry_run", False)),
            )
            actions.append(action)
            checks.append(
                {
                    "trade_id": trade_id,
                    "instrument": self.settings.instrument,
                    "profile": profile,
                    "side": side.value,
                    "status": action["kind"],
                    "reason": decision.reason,
                    "unrealized_profit": profit_home,
                    "stop_loss": rounded_stop,
                    "take_profit": rounded_target,
                }
            )
        stale = set(state["trades"]) - active_ids
        for trade_id in stale:
            stored_stale = state["trades"][trade_id]
            magic = int(stored_stale["legacy_magic"])
            stale_slot = int(stored_stale.get("slot", 1))
            if stale_slot == 2:
                state["slot2_last_activity_h4_bar"][str(magic)] = h4_bar
            else:
                state["last_exit_h4_bar"][str(magic)] = h4_bar
                state["slot2_last_activity_h4_bar"][str(magic)] = h4_bar
            del state["trades"][trade_id]
            changed = True
        return actions, checks, changed

    def _resolve_entry_slot(
        self,
        decision: RuleBasedEntryDecision,
        h4_bar: str,
        h4_adx: float,
        trades: Sequence[Mapping[str, Any]],
        orders: Sequence[Mapping[str, Any]],
        state: Mapping[str, Any],
    ) -> tuple[int, str | None, str | None]:
        """Return (slot, parent_trade_id, block_reason) for a candidate entry."""
        magic = decision.legacy_magic
        inst_trades: list[tuple[str, int, int, Mapping[str, Any]]] = []
        inst_orders: list[tuple[str, int, int, Mapping[str, Any]]] = []
        for item in trades:
            if not self._is_current_instrument(item):
                continue
            identity = _trade_identity(item)
            if identity is not None:
                inst_trades.append((identity[0], identity[1], _trade_slot(item), item))
        for item in orders:
            if not self._is_current_instrument(item):
                continue
            identity = _trade_identity(item)
            if identity is not None:
                inst_orders.append((identity[0], identity[1], _trade_slot(item), item))

        # No open trades and no pending orders -> standard Slot 1 evaluation
        if not inst_trades and not inst_orders:
            if state["last_exit_h4_bar"].get(str(magic)) == h4_bar:
                return 1, None, "frequency_or_existing_exposure_safeguard"
            return 1, None, None

        # Pending order already exists -> never open another order
        if inst_orders:
            return 1, None, "frequency_or_existing_exposure_safeguard"

        # Exactly one open Slot 1 trade and no Slot 2 -> check conditional same-direction add-on
        slot1_trades = [t for t in inst_trades if t[2] == 1]
        slot2_trades = [t for t in inst_trades if t[2] == 2]
        addon = self.addon_configs[decision.profile]
        if len(slot1_trades) == 1 and not slot2_trades and addon.enabled:
            parent_id, parent_magic, _, parent_trade = slot1_trades[0]
            parent_profile = _profile_for_magic(parent_magic)
            if parent_profile != decision.profile:
                return 2, None, "frequency_or_existing_exposure_safeguard"
            if h4_adx < addon.min_h4_adx:
                return 2, None, "addon_adx_below_threshold"
            if state.get("slot2_last_activity_h4_bar", {}).get(str(magic)) == h4_bar:
                return 2, None, "frequency_or_existing_exposure_safeguard"
            parent_open_time = str(parent_trade.get("openTime", "")).strip()
            if parent_open_time and _parse_time(parent_open_time) >= _parse_time(h4_bar):
                return 2, None, "frequency_or_existing_exposure_safeguard"
            return 2, parent_id, None

        # When Slot 2 is already open or add-on mode is enabled on either profile,
        # enforce the strict Max-2 / no-opposite-hedge cap even on hedging accounts.
        if slot2_trades or any(cfg.enabled for cfg in self.addon_configs.values()):
            return 1, None, "frequency_or_existing_exposure_safeguard"

        # Fallback to legacy hedging-aware safeguard only when add-on is disabled on both profiles.
        if self._frequency_blocked(decision, h4_bar, trades, orders, state):
            return 1, None, "frequency_or_existing_exposure_safeguard"
        return 1, None, None

    def _frequency_blocked(
        self,
        decision: RuleBasedEntryDecision,
        h4_bar: str,
        trades: Sequence[Mapping[str, Any]],
        orders: Sequence[Mapping[str, Any]],
        state: Mapping[str, Any],
    ) -> bool:
        magic = decision.legacy_magic
        if state["last_exit_h4_bar"].get(str(magic)) == h4_bar:
            return True
        for item in (*trades, *orders):
            if not self._is_current_instrument(item):
                continue
            identity = _trade_identity(item)
            timestamp = item.get("openTime", item.get("createTime", ""))
            if identity:
                if not self._account_hedging_enabled():
                    return True
                if identity[1] == magic and str(timestamp).strip() and _parse_time(str(timestamp)) >= _parse_time(h4_bar):
                    return True
        return False

    def _submit_entry(
        self,
        decision: RuleBasedEntryDecision,
        h4_bar: str,
        *,
        slot: int = 1,
        parent_trade_id: str | None = None,
    ) -> dict[str, Any]:
        stamp = re.sub(r"[^0-9]", "", h4_bar)[:12]
        namespace = ""
        if self.settings.namespace_instrument_client_ids:
            namespace = f"-{self.settings.instrument.lower().replace('_', '')}"
        slot_tag = f"-s{slot}" if slot != 1 else ""
        client_id = f"qb-rbt{namespace}-p{decision.profile}{slot_tag}-{stamp}"
        expires = datetime.now(timezone.utc) + timedelta(minutes=decision.expiration_minutes)
        base_units = self.settings.units_for_profile(decision.profile)
        units = base_units * self.addon_configs[decision.profile].size_ratio if slot == 2 else base_units
        metadata: dict[str, Any] = {
            "legacy_magic": decision.legacy_magic,
            "profile": decision.profile,
            "slot": slot,
        }
        if parent_trade_id is not None:
            metadata["parent_trade_id"] = parent_trade_id
        intent = OrderIntent(
            strategy_id=STRATEGY_TAGS[decision.profile],
            instrument=self.settings.instrument,
            side=decision.side,
            units=units,
            stop_loss=self._round_price(decision.stop_loss),
            take_profit=self._round_price(decision.take_profit),
            client_order_id=client_id,
            order_type=OrderType(decision.order_type.value),
            price=self._round_price(decision.entry_price) if decision.order_type.value == "LIMIT" else None,
            gtd_time=expires.isoformat().replace("+00:00", "Z") if decision.order_type.value == "LIMIT" else None,
            metadata=metadata,
        )
        action = {
            "kind": "ENTRY",
            "profile": decision.profile,
            "slot": slot,
            "parent_trade_id": parent_trade_id,
            "instrument": self.settings.instrument,
            "side": decision.side.value,
            "order_type": decision.order_type.value,
            "units": intent.units,
            "client_order_id": client_id,
            "signal_price": decision.entry_price,
            "requested_price": intent.price,
            "stop_loss": decision.stop_loss,
            "take_profit": decision.take_profit,
            "signal_stop_distance": abs(decision.entry_price - decision.stop_loss),
            "signal_target_distance": abs(decision.take_profit - decision.entry_price),
            "signal_h4_bar": h4_bar,
            "signal_reason": decision.reason,
        }
        maximum_units = self.settings.maximum_order_units
        if maximum_units is not None and intent.units > maximum_units:
            action.update(
                {
                    "dry_run": True,
                    "accepted": False,
                    "execution_block_reason": "maximum_order_units_exceeded",
                    "maximum_order_units": maximum_units,
                }
            )
            return action
        if (
            self.broker.config.allow_order_submission
            and self.settings.entry_submission_enabled
        ):
            execution = self.broker.submit_order(intent)
            action.update({"accepted": execution.accepted, "broker_order_id": execution.broker_order_id})
        else:
            action["dry_run"] = True
        return action

    def _is_current_instrument(self, item: Mapping[str, Any]) -> bool:
        instrument = item.get("instrument")
        return instrument is None or str(instrument) == self.settings.instrument

    def _round_price(self, price: float | None) -> float | None:
        if price is None:
            return None
        if self._display_precision is None:
            instruments = self.broker.get_account_instruments([self.settings.instrument])
            if not instruments or instruments[0].get("displayPrecision") is None:
                raise ValueError("OANDA instrument metadata lacks displayPrecision")
            self._display_precision = int(instruments[0]["displayPrecision"])
        return round(float(price), self._display_precision)

    def _account_hedging_enabled(self) -> bool:
        if self._hedging_enabled is None:
            self._hedging_enabled = bool(self.broker.get_account_summary().get("hedgingEnabled", False))
        return self._hedging_enabled

    def _usd_to_home_conversion(self) -> tuple[float, float]:
        payload = self.broker.get_pricing_context([self.settings.instrument])
        for item in payload.get("homeConversions", []):
            if item.get("currency") == "USD":
                fallback = float(item.get("positionValue", 0.0))
                gain = float(item.get("accountGain", fallback))
                loss = float(item.get("accountLoss", fallback))
                if gain > 0 and loss > 0:
                    return gain, loss
        raise ValueError("OANDA pricing context lacks USD-to-home conversion")

    def run_forever(self) -> None:
        while True:
            try:
                self.run_once()
            except Exception as exc:
                log_event(LOGGER, logging.ERROR, "rule_based.cycle.failed", exc_info=True, error_type=type(exc).__name__, error=str(exc))
            time.sleep(self.settings.poll_seconds)


def _trade_identity(item: Mapping[str, Any]) -> tuple[str, int] | None:
    extensions = item.get("clientExtensions", {})
    if not isinstance(extensions, Mapping):
        return None
    match = re.search(r"(?:^|\|)m=(\d+)(?:\||$)", str(extensions.get("comment", "")))
    if not match:
        tag = str(extensions.get("tag", ""))
        magic = 73834 if tag == STRATEGY_TAGS[1] else (63834 if tag == STRATEGY_TAGS[2] else None)
    else:
        magic = int(match.group(1))
    identifier = item.get("id")
    if identifier is None or magic is None or _profile_for_magic(magic) is None:
        return None
    return str(identifier), int(magic)


def _trade_slot(item: Mapping[str, Any]) -> int:
    extensions = item.get("clientExtensions", {})
    if not isinstance(extensions, Mapping):
        return 1
    comment = str(extensions.get("comment", ""))
    match = re.search(r"(?:^|\|)s=(\d+)(?:\||$)", comment)
    if match:
        return int(match.group(1))
    client_id = str(extensions.get("id", ""))
    if "-s2-" in client_id:
        return 2
    return 1


def _trade_parent_id(item: Mapping[str, Any]) -> str | None:
    extensions = item.get("clientExtensions", {})
    if not isinstance(extensions, Mapping):
        return None
    comment = str(extensions.get("comment", ""))
    match = re.search(r"(?:^|\|)parent=([^|]+)(?:\||$)", comment)
    return match.group(1) if match else None


def _profile_for_magic(magic: int | str) -> int | None:
    """Route every child magic by the intentional first-five-digit family."""

    value = str(magic)
    for prefix, profile in MAGIC_TO_PROFILE.items():
        if value.startswith(str(prefix)):
            return profile
    return None


def _dependent_price(trade: Mapping[str, Any], field: str) -> float:
    order = trade.get(field, {})
    if isinstance(order, Mapping) and order.get("price") is not None:
        return float(order["price"])
    return 0.0


def _parse_time(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    if "." in normalized:
        prefix, remainder = normalized.split(".", 1)
        zone_idx = -1
        for delim in ("+", "-"):
            idx = remainder.find(delim)
            if idx != -1:
                zone_idx = idx
                break
        if zone_idx != -1:
            fraction = remainder[:zone_idx]
            zone = remainder[zone_idx:]
            normalized = f"{prefix}.{fraction[:6]}{zone}"
        else:
            normalized = f"{prefix}.{remainder[:6]}"
    return datetime.fromisoformat(normalized)


def _h4_bars_open(opened_at: str, h4_candles: Sequence[Mapping[str, Any]]) -> int:
    opened = _parse_time(opened_at)
    starts = [_parse_time(str(candle["time"])) for candle in h4_candles]
    if not starts:
        raise ValueError("H4 candle history is required to calculate position age")
    opened_index = bisect.bisect_right(starts, opened) - 1
    if opened_index < 0:
        return len(starts) - 1
    return max(0, len(starts) - 1 - opened_index)


def build_from_environment() -> Any:
    account_id = os.getenv("OANDA_ACCOUNT_ID", "").strip()
    api_token = os.getenv("OANDA_API_TOKEN", "").strip()
    if not account_id or not api_token:
        raise ValueError("OANDA_ACCOUNT_ID and OANDA_API_TOKEN are required")
    allow_orders = os.getenv("QB_ENABLE_ORDER_SUBMISSION", "false").strip().lower() in {"1", "true", "yes", "on"}
    environment = os.getenv("OANDA_ENVIRONMENT", "practice").strip().lower()
    if environment == "live" and allow_orders and os.getenv("QB_LIVE_TRADING_CONFIRMATION") != "I_UNDERSTAND_LIVE_ORDERS":
        raise ValueError("live order submission requires QB_LIVE_TRADING_CONFIRMATION")
    broker = OandaBroker(OandaConfig(account_id, api_token, environment, allow_orders, float(os.getenv("QB_OANDA_TIMEOUT_SECONDS", "15"))))
    settings = RuleBasedOandaSettings(
        instrument=os.getenv("QB_RULE_INSTRUMENT", "EUR_USD").strip(),
        units=float(os.getenv("QB_RULE_UNITS", "1000")),
        exit_threshold_scale=float(
            os.getenv(
                "QB_RULE_EXIT_THRESHOLD_SCALE",
                os.getenv("QB_RULE_RISK_MULTIPLIER", "1"),
            )
        ),
        candle_count=int(os.getenv("QB_RULE_CANDLE_COUNT", "1500")),
        candle_price=os.getenv("QB_RULE_CANDLE_PRICE", "B").strip().upper(),
        poll_seconds=float(os.getenv("QB_RULE_POLL_SECONDS", "60")),
        state_path=Path(os.getenv("QB_RULE_STATE_PATH", "logs/oanda_rule_based_state.json")),
    )
    pair_config_path = os.getenv("QB_RULE_PAIR_CONFIG_PATH", "").strip()
    if pair_config_path:
        # Import here to avoid a module cycle: the portfolio runner composes
        # this single-pair trader.
        from quantbrain.services.oanda_multi_currency_trend import OandaMultiCurrencyTrendTrader
        from quantbrain.strategies.rule_based_trend_presets import load_rule_based_portfolio

        return OandaMultiCurrencyTrendTrader(
            broker, settings, load_rule_based_portfolio(pair_config_path)
        )
    return OandaRuleBasedTrendTrader(broker, settings)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    configure_logging(**logging_settings_from_environment())
    trader = build_from_environment()
    if args.once:
        trader.run_once()
    else:
        trader.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
