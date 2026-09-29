"""Local web console for one isolated QuantBrain OANDA execution instance."""

from __future__ import annotations

import argparse
from collections import deque
import fcntl
import hashlib
import html
import ipaddress
import json
import logging
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from quantbrain.brokers.oanda import OandaBroker, OandaConfig
from quantbrain.control import STRATEGY_IDS, StrategyControlStore
from quantbrain.observability import (
    configure_logging,
    log_event,
    logging_settings_from_environment,
    set_static_log_context,
)
from quantbrain.performance import OandaPerformanceMonitor
from quantbrain.services.oanda_h3_shadow import OandaH3ShadowSettings, OandaH3ShadowTrader
from quantbrain.services.oanda_multi_currency_trend import OandaMultiCurrencyTrendTrader
from quantbrain.services.oanda_rule_based_trend import (
    OandaRuleBasedTrendTrader,
    RuleBasedOandaSettings,
    _dependent_price,
    _profile_for_magic,
    _trade_identity,
)
from quantbrain.strategies.rule_based_trend_presets import (
    RuleBasedPortfolioParameters,
    load_rule_based_portfolio,
)


LOGGER = logging.getLogger("quantbrain.control_console")
STATIC_DIR = Path(__file__).resolve().parents[1] / "console_static"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _masked_account_id(account_id: str) -> str:
    if len(account_id) <= 4:
        return account_id
    return f"••••{account_id[-4:]}"


def _account_state_path(path: Path, account_id: str, default_account_id: str) -> Path:
    """Keep legacy state on the primary account and isolate every subaccount."""

    if account_id == default_account_id:
        return path
    suffix = "".join(character.lower() for character in account_id if character.isalnum())[-12:]
    return path.with_name(f"{path.stem}.{suffix}{path.suffix}")


def _account_key(environment: str, account_id: str) -> str:
    """Stable non-reversible identifier for account-scoped performance records."""

    # Preserve existing practice-ledger identity while namespacing live accounts.
    identity = account_id if environment == "practice" else f"{environment}:{account_id}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


@dataclass
class WorkerStatus:
    state: str = "WAITING"
    last_started_at: str | None = None
    last_completed_at: str | None = None
    next_run_at: str | None = None
    last_error: str | None = None
    last_result: Mapping[str, Any] | None = None


class PracticeStrategySupervisor:
    """Run one environment/account instance with isolated control and state."""

    def __init__(
        self,
        broker: OandaBroker,
        shadow_broker: OandaBroker,
        store: StrategyControlStore,
        rule_settings: RuleBasedOandaSettings,
        shadow_settings: OandaH3ShadowSettings,
        rule_portfolio: RuleBasedPortfolioParameters | None = None,
        performance_state_path: str | Path | None = None,
        forward_ledger_path: str | Path | None = None,
        performance_poll_seconds: float = 300.0,
        performance_bootstrap_transaction_id: str | None = "1",
        instance_id: str = "practice",
        live_trading_allowed: bool = False,
        maximum_order_units: float | None = None,
    ) -> None:
        if broker.config.environment != shadow_broker.config.environment:
            raise ValueError("rule and shadow brokers must use the same environment")
        if shadow_broker.config.allow_order_submission:
            raise ValueError("the H3 shadow broker must not allow orders")
        if not instance_id or not all(
            character.isalnum() or character in {"-", "_"} for character in instance_id
        ):
            raise ValueError("instance_id may contain only letters, numbers, '-' and '_'")
        self.broker = broker
        self.instance_id = instance_id
        self.environment = broker.config.environment
        self.live_trading_allowed = bool(live_trading_allowed)
        self.maximum_order_units = maximum_order_units
        self.store = store
        self._base_rule_settings = rule_settings
        self._base_shadow_settings = shadow_settings
        self._rule_portfolio = rule_portfolio
        self._default_rule_account_id = broker.config.account_id
        state_directory = rule_settings.state_path.expanduser().resolve().parent
        self._base_performance_state_path = Path(
            performance_state_path or state_directory / "oanda_performance_state.json"
        )
        self._forward_ledger_path = Path(
            forward_ledger_path or state_directory / "oanda_forward_ledger.jsonl"
        )
        self._performance_poll_seconds = performance_poll_seconds
        self._performance_bootstrap_transaction_id = performance_bootstrap_transaction_id
        configured = self.store.configure_account_assignments(
            self._default_rule_account_id
        )
        if self.environment == "live" and configured["practice_execution_enabled"]:
            configured = self.store.set_practice_execution(
                False, actor="live-startup-disarm"
            )
        selected_account = configured["account_assignments"]["rule_based"]
        self.broker.config = replace(self.broker.config, account_id=selected_account)
        persisted_execution = bool(configured["practice_execution_enabled"])
        self._rule_trader = self._build_rule_trader(
            selected_account, entry_submission_enabled=persisted_execution
        )
        self._performance_monitor = self._build_performance_monitor(selected_account)
        self.store.configure_rule_pairs(self._pair_control_defaults())
        self._shadow_trader = OandaH3ShadowTrader(shadow_broker, shadow_settings)
        self._lock = threading.RLock()
        self._cycle_lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._force_rule = False
        self._force_shadow = False
        self._statuses = {
            "rule_based": WorkerStatus(),
            "profile_5_h3_shadow": WorkerStatus(state="PAUSED"),
        }
        self._activity: deque[dict[str, Any]] = deque(maxlen=100)
        self._account_cache: tuple[float, dict[str, Any]] | None = None
        self._accounts_cache: tuple[float, list[dict[str, Any]]] | None = None
        # The broker write path remains available for protective exit management.
        # The independent setting on each rule trader gates new entries only.
        self.broker.config = replace(
            self.broker.config, allow_order_submission=True
        )

    def _build_rule_trader(
        self, account_id: str, *, entry_submission_enabled: bool | None = None
    ):
        if entry_submission_enabled is None:
            entry_submission_enabled = bool(
                self.store.load()["practice_execution_enabled"]
            )
        settings = replace(
            self._base_rule_settings,
            state_path=_account_state_path(
                self._base_rule_settings.state_path,
                account_id,
                self._default_rule_account_id,
            ),
            entry_submission_enabled=entry_submission_enabled,
            maximum_order_units=self.maximum_order_units,
        )
        if self._rule_portfolio is not None:
            return OandaMultiCurrencyTrendTrader(
                self.broker, settings, self._rule_portfolio
            )
        return OandaRuleBasedTrendTrader(self.broker, settings)

    def _build_performance_monitor(self, account_id: str) -> OandaPerformanceMonitor:
        return OandaPerformanceMonitor(
            self.broker,
            state_path=_account_state_path(
                self._base_performance_state_path,
                account_id,
                self._default_rule_account_id,
            ),
            poll_seconds=self._performance_poll_seconds,
            account_key=_account_key(self.environment, account_id),
            instance_id=self.instance_id,
            environment=self.environment,
            ledger_path=self._forward_ledger_path,
            bootstrap_transaction_id=self._performance_bootstrap_transaction_id,
        )

    def _pair_control_defaults(self) -> dict[str, dict[str, Any]]:
        if isinstance(self._rule_trader, OandaMultiCurrencyTrendTrader):
            pairs = self._rule_trader.portfolio.pairs
        else:
            pairs = (self._rule_trader.parameters,)
        defaults: dict[str, dict[str, Any]] = {}
        for pair in pairs:
            configured_profiles = (
                pair.enabled_profiles
                if isinstance(self._rule_trader, OandaMultiCurrencyTrendTrader)
                else (1, 2)
            )
            defaults[pair.instrument] = {
                f"profile_{profile}": {
                    "enabled": profile in configured_profiles,
                    "parameters": {
                        "units": pair.units_for_profile(profile),
                        "exit_threshold_scale": pair.exit_scale_for_profile(profile),
                        "entries": asdict(pair.entries),
                        "exits": asdict(pair.exits),
                    },
                }
                for profile in (1, 2)
            }
        return defaults

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._scheduler, name="quantbrain-strategy-supervisor", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def configuration_changed(self) -> None:
        with self._lock:
            self._force_rule = True
            self._force_shadow = True
        self._wake.set()

    def set_practice_execution(self, enabled: bool) -> dict[str, Any]:
        """Change new-entry execution only between complete strategy cycles."""

        if self.environment == "live" and enabled and not self.live_trading_allowed:
            raise ValueError(
                "live entries are locked; set the server-side live trading guard "
                "and restart this instance"
            )

        with self._cycle_lock:
            state = self.store.set_practice_execution(enabled)
            if isinstance(self._rule_trader, OandaMultiCurrencyTrendTrader):
                self._rule_trader.apply_entry_submission(enabled)
            else:
                self._rule_trader.settings = replace(
                    self._rule_trader.settings,
                    entry_submission_enabled=enabled,
                )
            with self._lock:
                self._account_cache = None
        self._wake.set()
        self.record_activity(
            "control",
            "WARNING" if enabled else "INFO",
            f"{self.environment.title()} new entries enabled"
            if enabled
            else f"{self.environment.title()} new entries disabled; exits remain active",
            {"enabled": enabled, "environment": self.environment},
        )
        return state

    def record_activity(
        self,
        source: str,
        level: str,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._activity.append(
                {
                    "timestamp": _utc_now(),
                    "source": source,
                    "level": level,
                    "message": message,
                    "details": dict(details or {}),
                }
            )

    def run_now(self, group: str) -> None:
        if group not in {"rule_based", "profile_5_h3_shadow"}:
            raise ValueError("unknown strategy group")
        if (
            group == "profile_5_h3_shadow"
            and not self.store.load()["strategies"]["profile_5_h3_shadow"]["enabled"]
        ):
            raise ValueError("enable Profile 5 H3 shadow before requesting a cycle")
        with self._lock:
            if group == "rule_based":
                self._force_rule = True
            else:
                self._force_shadow = True
        self._wake.set()

    def account_status(self, *, maximum_age: float = 10.0) -> dict[str, Any]:
        now = time.monotonic()
        entry_execution_enabled = bool(
            self.store.load()["practice_execution_enabled"]
        )
        with self._lock:
            if self._account_cache and now - self._account_cache[0] < maximum_age:
                return dict(self._account_cache[1])
        with self._cycle_lock:
            try:
                summary = self.broker.get_account_summary()
                payload = {
                    "connected": True,
                    "name": str(summary.get("alias") or "Unnamed OANDA account"),
                    "account_id": _masked_account_id(self.broker.config.account_id),
                    "environment": self.environment.upper(),
                    "currency": summary.get("currency"),
                    "balance": summary.get("balance"),
                    "nav": summary.get("NAV"),
                    "unrealized_pl": summary.get("unrealizedPL"),
                    "open_trade_count": summary.get("openTradeCount"),
                    "pending_order_count": summary.get("pendingOrderCount"),
                    "hedging_enabled": summary.get("hedgingEnabled"),
                    "orders_enabled": entry_execution_enabled,
                    "checked_at": _utc_now(),
                }
            except Exception as exc:
                payload = {
                    "connected": False,
                    "name": f"OANDA {self.environment} account unavailable",
                    "account_id": _masked_account_id(self.broker.config.account_id),
                    "environment": self.environment.upper(),
                    "orders_enabled": entry_execution_enabled,
                    "error": str(exc),
                    "checked_at": _utc_now(),
                }
        with self._lock:
            self._account_cache = (now, payload)
        return dict(payload)

    def authorized_accounts(self, *, maximum_age: float = 30.0) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            if self._accounts_cache and now - self._accounts_cache[0] < maximum_age:
                return [dict(item) for item in self._accounts_cache[1]]
        with self._cycle_lock:
            current = self.broker.config.account_id
            original_config = self.broker.config
            try:
                getter = getattr(self.broker, "get_authorized_accounts", None)
                raw = getter() if getter is not None else [{"id": current}]
                result: list[dict[str, Any]] = []
                for item in raw:
                    account_id = str(item["id"])
                    self.broker.config = replace(self.broker.config, account_id=account_id)
                    try:
                        summary = self.broker.get_account_summary()
                        result.append(
                            {
                                "account_id": account_id,
                                "masked_account_id": _masked_account_id(account_id),
                                "name": str(summary.get("alias") or "Unnamed OANDA account"),
                                "currency": summary.get("currency"),
                                "hedging_enabled": summary.get("hedgingEnabled"),
                                "available": True,
                            }
                        )
                    except Exception as exc:
                        result.append(
                            {
                                "account_id": account_id,
                                "masked_account_id": _masked_account_id(account_id),
                                "name": "API access unavailable",
                                "currency": None,
                                "hedging_enabled": None,
                                "available": False,
                                "error": str(exc),
                            }
                        )
            except Exception as exc:
                result = [
                    {
                        "account_id": current,
                        "masked_account_id": _masked_account_id(current),
                        "name": "Account discovery failed",
                        "currency": None,
                        "hedging_enabled": None,
                        "available": False,
                        "error": str(exc),
                    }
                ]
            finally:
                self.broker.config = original_config
        with self._lock:
            self._accounts_cache = (now, result)
        return [dict(item) for item in result]

    def set_rule_account(self, account_id: str) -> Mapping[str, Any]:
        """Switch the shared P1/P2 worker only when the old account is flat."""

        with self._cycle_lock:
            current = self.broker.config.account_id
            if account_id == current:
                return self.store.load()
            allowed = {
                item["account_id"]: item
                for item in self.authorized_accounts(maximum_age=0)
            }
            if account_id not in allowed:
                raise ValueError("account is not authorized by the current API token")
            if not allowed[account_id].get("available"):
                raise ValueError(
                    "account is visible but API access is unavailable; regenerate the "
                    "OANDA personal access token"
                )
            open_trades = self.broker.get_open_trades()
            pending_getter = getattr(self.broker, "get_pending_orders", None)
            pending_orders = pending_getter() if pending_getter is not None else []
            if open_trades or pending_orders:
                raise ValueError(
                    "close all trades and pending orders on the current rule account "
                    "before switching"
                )
            previous = self.broker.config
            self.broker.config = replace(
                previous, account_id=account_id, allow_order_submission=True
            )
            try:
                self.broker.get_account_summary()
                trader = self._build_rule_trader(
                    account_id, entry_submission_enabled=False
                )
            except Exception:
                self.broker.config = previous
                raise
            state = self.store.set_rule_account(account_id)
            self._rule_trader = trader
            self._performance_monitor = self._build_performance_monitor(account_id)
            with self._lock:
                self._account_cache = None
                self._accounts_cache = None
            self.record_activity(
                "control",
                "WARNING",
                f"P1/P2 {self.environment} account changed; new entries were turned off.",
                {"account_id": _masked_account_id(account_id)},
            )
            return state

    def open_positions(self) -> list[dict[str, Any]]:
        with self._cycle_lock:
            try:
                trades = self.broker.get_open_trades()
            except Exception as exc:
                return [{"error": str(exc)}]
        positions: list[dict[str, Any]] = []
        for trade in trades:
            identity = _trade_identity(trade)
            magic = identity[1] if identity else None
            profile = _profile_for_magic(magic) if magic is not None else None
            current_units = float(trade.get("currentUnits", 0.0))
            positions.append(
                {
                    "trade_id": trade.get("id"),
                    "instrument": trade.get("instrument"),
                    "side": "BUY" if current_units > 0 else "SELL",
                    "units": abs(current_units),
                    "entry_price": trade.get("price"),
                    "open_time": trade.get("openTime"),
                    "unrealized_pl": trade.get("unrealizedPL"),
                    "stop_loss": _dependent_price(trade, "stopLossOrder") or None,
                    "take_profit": _dependent_price(trade, "takeProfitOrder") or None,
                    "profile": profile,
                    "magic": magic,
                    "managed": profile is not None,
                }
            )
        return positions

    def public_status(self) -> dict[str, Any]:
        control = self.store.load()
        with self._lock:
            workers = {name: asdict(status) for name, status in self._statuses.items()}
            activity = list(reversed(self._activity))[:40]
        return {
            "instance": {
                "instance_id": self.instance_id,
                "environment": self.environment,
                "live": self.environment == "live",
                "live_trading_allowed": self.live_trading_allowed,
                "maximum_order_units": self.maximum_order_units,
            },
            "account": self.account_status(),
            "accounts": {
                "rule_based": self.authorized_accounts(),
                "selected_rule_account_id": control["account_assignments"]["rule_based"],
            },
            "control": control,
            "workers": workers,
            "activity": activity,
            "open_positions": self.open_positions(),
            "rule_pairs": self.rule_pair_status(),
            "performance_monitor": self.performance_monitor_status(),
            "safety": {
                "practice_only": self.environment == "practice",
                "live_instance": self.environment == "live",
                "live_trading_allowed": self.live_trading_allowed,
                "maximum_order_units": self.maximum_order_units,
                "entry_execution_enabled": bool(
                    control["practice_execution_enabled"]
                ),
                "disabled_rule_strategy_behavior": (
                    "New entries stop; existing positions keep their protective exit management."
                ),
                "h3_shadow_can_submit_orders": False,
            },
        }

    def performance_monitor_status(self) -> dict[str, Any]:
        monitor = self._performance_monitor
        return {
            "instance_id": self.instance_id,
            "environment": self.environment,
            "account_key": monitor.account_key,
            "last_capture_at": monitor.last_capture_at,
            "last_transaction_id": monitor.state.last_transaction_id,
            "tracked_open_trades": len(monitor.state.trade_contexts or {}),
            "ledger_path": str(monitor.ledger_path) if monitor.ledger_path else None,
            "healthy": monitor.last_error is None,
            "last_error": monitor.last_error,
        }

    def rule_pair_status(self) -> dict[str, Any]:
        pair_profiles = self.store.load()["pair_profiles"]
        if isinstance(self._rule_trader, OandaMultiCurrencyTrendTrader):
            return {
                "mode": "MULTI_CURRENCY",
                "pairs": [
                    {
                        "instrument": instrument,
                        "configured_profiles": list(
                            profile
                            for profile in (1, 2)
                            if pair_profiles[instrument][f"profile_{profile}"]["enabled"]
                        ),
                        "active_profiles": list(trader.settings.enabled_profiles),
                        "profile_1_units": trader.settings.units_for_profile(1),
                        "profile_2_units": trader.settings.units_for_profile(2),
                        "profile_1_exit_threshold_scale": trader.settings.exit_scale_for_profile(1),
                        "profile_2_exit_threshold_scale": trader.settings.exit_scale_for_profile(2),
                        "profiles": pair_profiles[instrument],
                    }
                    for instrument, trader in self._rule_trader.traders.items()
                ],
            }
        settings = self._rule_trader.settings
        return {
            "mode": "SINGLE_CURRENCY",
            "pairs": [
                {
                    "instrument": settings.instrument,
                    "configured_profiles": [1, 2],
                    "active_profiles": list(settings.enabled_profiles),
                    "profile_1_units": settings.units_for_profile(1),
                    "profile_2_units": settings.units_for_profile(2),
                    "profile_1_exit_threshold_scale": settings.exit_scale_for_profile(1),
                    "profile_2_exit_threshold_scale": settings.exit_scale_for_profile(2),
                    "profiles": pair_profiles[settings.instrument],
                }
            ],
        }

    def _scheduler(self) -> None:
        next_rule = 0.0
        next_shadow = 0.0
        while not self._stop.is_set():
            state = self.store.load()
            strategies = state["strategies"]
            now = time.monotonic()
            with self._lock:
                force_rule, force_shadow = self._force_rule, self._force_shadow
                self._force_rule = self._force_shadow = False
            if force_rule or now >= next_rule:
                enabled = tuple(
                    profile
                    for profile in (1, 2)
                    if strategies[f"profile_{profile}"]["enabled"]
                )
                if isinstance(self._rule_trader, OandaMultiCurrencyTrendTrader):
                    self._rule_trader.apply_pair_profile_controls(
                        state["pair_profiles"]
                    )
                    self._rule_trader.apply_profile_controls(enabled)
                else:
                    instrument = self._rule_trader.settings.instrument
                    profiles = state["pair_profiles"][instrument]
                    for profile in (1, 2):
                        parameters = profiles[f"profile_{profile}"]["parameters"]
                        self._rule_trader.configure_profile_parameters(
                            profile,
                            entry_parameters=parameters["entries"],
                            exit_parameters=parameters["exits"],
                        )
                    self._rule_trader.apply_profile_controls(
                        tuple(
                            profile
                            for profile in enabled
                            if profiles[f"profile_{profile}"]["enabled"]
                        ),
                    )
                    self._rule_trader.apply_pair_sizing(
                        float(profiles["profile_1"]["parameters"]["units"]),
                        float(profiles["profile_2"]["parameters"]["units"]),
                        float(profiles["profile_1"]["parameters"]["exit_threshold_scale"]),
                        float(profiles["profile_2"]["parameters"]["exit_threshold_scale"]),
                    )
                self._run_worker("rule_based", self._rule_trader.run_once)
                next_rule = time.monotonic() + self._base_rule_settings.poll_seconds
            shadow = strategies["profile_5_h3_shadow"]
            if shadow["enabled"] and (force_shadow or now >= next_shadow):
                interval = float(shadow["parameters"]["poll_seconds"])
                self._shadow_trader.settings = replace(
                    self._base_shadow_settings, poll_seconds=interval
                )
                self._run_worker("profile_5_h3_shadow", self._shadow_trader.run_once)
                next_shadow = time.monotonic() + interval
            elif not shadow["enabled"]:
                next_shadow = 0.0
                with self._lock:
                    if self._statuses["profile_5_h3_shadow"].state != "RUNNING":
                        self._statuses["profile_5_h3_shadow"].state = "PAUSED"
                        self._statuses["profile_5_h3_shadow"].next_run_at = None
            with self._lock:
                self._statuses["rule_based"].next_run_at = datetime.fromtimestamp(
                    time.time() + max(0.0, next_rule - time.monotonic()), timezone.utc
                ).isoformat().replace("+00:00", "Z")
                if shadow["enabled"]:
                    self._statuses["profile_5_h3_shadow"].next_run_at = datetime.fromtimestamp(
                        time.time() + max(0.0, next_shadow - time.monotonic()), timezone.utc
                    ).isoformat().replace("+00:00", "Z")
            self._wake.wait(timeout=1.0)
            self._wake.clear()

    def _run_worker(self, name: str, callback: Callable[[], Mapping[str, Any]]) -> None:
        with self._lock:
            status = self._statuses[name]
            status.state = "RUNNING"
            status.last_started_at = _utc_now()
            status.last_error = None
        self.record_activity(name, "INFO", self._worker_started_message(name))
        try:
            with self._cycle_lock:
                result = callback()
        except Exception as exc:
            with self._lock:
                status.state = "ERROR"
                status.last_error = f"{type(exc).__name__}: {exc}"
            log_event(
                LOGGER,
                logging.ERROR,
                "console.worker.failed",
                exc_info=True,
                worker=name,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            self.record_activity(
                name,
                "ERROR",
                f"Cycle failed: {type(exc).__name__}: {exc}",
            )
        else:
            with self._lock:
                status.state = "HEALTHY"
                status.last_result = dict(result)
                status.last_completed_at = _utc_now()
            message, details = self._completed_activity(name, result)
            self.record_activity(name, "INFO", message, details)
            if name == "rule_based":
                self._record_exit_activity(result.get("actions", []))
                try:
                    self._performance_monitor.register_actions(
                        [
                            item
                            for item in result.get("actions", [])
                            if isinstance(item, Mapping)
                        ],
                        self._performance_context(),
                    )
                except Exception as exc:
                    log_event(
                        LOGGER,
                        logging.ERROR,
                        "performance.action_registration.failed",
                        exc_info=True,
                        account_key=self._performance_monitor.account_key,
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
        if name == "rule_based":
            self._capture_performance()

    def _performance_context(self) -> dict[str, Any]:
        state = self.store.load()
        pair_profiles = state.get("pair_profiles", {})
        encoded = json.dumps(
            pair_profiles, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return {
            "control_revision": state.get("revision"),
            "parameter_hash": hashlib.sha256(encoded).hexdigest(),
            "pair_profiles": pair_profiles,
        }

    def _capture_performance(self, *, force: bool = False) -> None:
        try:
            with self._cycle_lock:
                captured = self._performance_monitor.capture(
                    force=force,
                    strategy_context=self._performance_context(),
                )
        except Exception as exc:
            self._performance_monitor.last_error = f"{type(exc).__name__}: {exc}"
            log_event(
                LOGGER,
                logging.ERROR,
                "performance.capture.failed",
                exc_info=True,
                account_key=self._performance_monitor.account_key,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            self.record_activity(
                "performance_monitor",
                "ERROR",
                f"Performance capture failed: {type(exc).__name__}: {exc}",
            )
            return
        if captured:
            self.record_activity(
                "performance_monitor",
                "INFO",
                "Account snapshot and new OANDA transactions recorded.",
                {
                    "account_key": self._performance_monitor.account_key,
                    "last_transaction_id": self._performance_monitor.state.last_transaction_id,
                    "tracked_open_trades": len(
                        self._performance_monitor.state.trade_contexts or {}
                    ),
                },
            )

    @staticmethod
    def _worker_started_message(name: str) -> str:
        return (
            "Profile 1/2 evaluation started"
            if name == "rule_based"
            else "Profile 5 H3 shadow evaluation started"
        )

    def _record_exit_activity(self, actions: list[Mapping[str, Any]]) -> None:
        for action in actions:
            kind = action.get("kind")
            suffix = " [dry run]" if action.get("dry_run") else ""
            if kind == "EXIT_CLOSE":
                message = (
                    f"Exit strategy closed {action.get('instrument', 'unknown pair')} "
                    f"trade {action.get('trade_id')} "
                    f"(reason: {action.get('reason')}){suffix}"
                )
            elif kind == "EXIT_REPLACE":
                message = (
                    f"Exit strategy updated {action.get('instrument', 'unknown pair')} "
                    f"trade {action.get('trade_id')} — "
                    f"stop-loss {action.get('stop_loss')}, take-profit {action.get('take_profit')} "
                    f"(reason: {action.get('reason')}){suffix}"
                )
            elif kind == "PENDING_CANCEL":
                message = (
                    f"{action.get('instrument', 'Unknown pair')} pending entry order "
                    f"{action.get('order_id')} cancelled "
                    f"(Profile {action.get('profile')} entries disabled){suffix}"
                )
            elif kind == "ENTRY":
                message = (
                    f"{action.get('instrument', 'Unknown pair')} Profile "
                    f"{action.get('profile')} {action.get('side')} "
                    f"{action.get('order_type')} entry action created{suffix}"
                )
            else:
                continue
            source = "entry_management" if kind == "ENTRY" else "exit_management"
            self.record_activity(source, "INFO", message, dict(action))

    @staticmethod
    def _completed_activity(
        name: str, result: Mapping[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        if name == "rule_based":
            instruments = result.get("instruments")
            if isinstance(instruments, Mapping):
                errors = dict(result.get("instrument_errors", {}))
                risk = dict(result.get("risk_management", {}))
                actions = list(result.get("actions", []))
                exit_parts = []
                for instrument, instrument_result in instruments.items():
                    instrument_risk = instrument_result.get("risk_management", {})
                    checked = int(instrument_risk.get("open_positions_checked", 0))
                    created = int(instrument_risk.get("exit_actions_created", 0))
                    if checked:
                        label = str(instrument).replace("_", "/")
                        outcome = f"{created} changed" if created else "protection retained"
                        exit_parts.append(f"{label} {checked} checked, {outcome}")
                exit_summary = (
                    f" Exits: {'; '.join(exit_parts)}."
                    if exit_parts
                    else " No open positions required exit checks."
                )
                message = (
                    f"Rule cycle complete — {len(instruments)} pair(s) checked; "
                    f"{risk.get('open_positions_checked', 0)} open position(s) checked; "
                    f"{len(actions)} action(s); {len(errors)} pair error(s)."
                    f"{exit_summary}"
                )
                return message, {
                    "instruments": instruments,
                    "instrument_errors": errors,
                    "risk_management": risk,
                    "exit_checks": list(result.get("exit_checks", [])),
                    "actions": actions,
                }
            labels = {
                "ENTRY_DISABLED": "entry off",
                "CRITERIA_NOT_MET": "criteria not met",
                "ENTRY_BLOCKED": "entry blocked by safeguard",
                "ENTRY_ACTION_CREATED": "entry action created",
            }
            entries = result.get("entry_results", {})
            p1 = labels.get(entries.get("profile_1", {}).get("status"), "unknown")
            p2 = labels.get(entries.get("profile_2", {}).get("status"), "unknown")
            risk = dict(result.get("risk_management", {}))
            actions = list(result.get("actions", []))
            action_text = (
                f"{len(actions)} action{'s' if len(actions) != 1 else ''}"
                if actions
                else "no order or exit action"
            )
            message = (
                f"Rule cycle complete — P1: {p1}; P2: {p2}; "
                f"{risk.get('open_positions_checked', 0)} open position(s) checked; "
                f"{action_text}."
            )
            return message, {
                "scope": result.get("scope"),
                "instrument": result.get("instrument"),
                "quote_time": result.get("quote_time"),
                "entry_results": entries,
                "risk_management": risk,
                "actions": actions,
            }
        instruments = result.get("instruments", {})
        open_count = sum(
            1
            for item in instruments.values()
            if isinstance(item, Mapping) and item.get("position_open")
        )
        message = (
            f"H3 shadow cycle complete — {len(instruments)} market(s) checked; "
            f"{open_count} paper position(s) open; "
            f"{result.get('closed_trades', 0)} total closed."
        )
        return message, {
            "instruments": instruments,
            "checkpoints": result.get("checkpoints"),
            "closed_trades": result.get("closed_trades"),
        }


class ConsoleApplication:
    def __init__(self, supervisor: PracticeStrategySupervisor, token: str | None = None) -> None:
        self.supervisor = supervisor
        self.store = supervisor.store
        self.token = token or secrets.token_urlsafe(32)

    def html(self) -> bytes:
        template = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return template.replace("__CONTROL_TOKEN__", html.escape(self.token, quote=True)).encode("utf-8")

    def update_strategy(self, strategy_id: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
        state = self.store.update_strategy(strategy_id, body)
        self.supervisor.configuration_changed()
        changed = state["strategies"][strategy_id]
        description: list[str] = []
        if "enabled" in body:
            description.append(
                "entries enabled" if changed["enabled"] else "entries disabled"
            )
        if "parameters" in body:
            description.append("parameters saved")
        self.supervisor.record_activity(
            "control",
            "INFO",
            f"{strategy_id.replace('_', ' ').title()} — {', '.join(description)}.",
            {
                "strategy_id": strategy_id,
                "enabled": changed["enabled"],
                "parameters": changed["parameters"],
                "control_revision": state["revision"],
            },
        )
        log_event(
            LOGGER,
            logging.INFO,
            "console.strategy_control.updated",
            strategy_id=strategy_id,
            enabled=changed["enabled"],
            parameters=changed["parameters"],
            control_revision=state["revision"],
        )
        return state

    def update_pair_profile(
        self, instrument: str, profile: int, body: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        state = self.store.update_pair_profile(instrument, profile, body)
        self.supervisor.configuration_changed()
        changed = state["pair_profiles"][instrument][f"profile_{profile}"]
        description: list[str] = []
        if "enabled" in body:
            description.append(
                "entries enabled" if changed["enabled"] else "entries disabled"
            )
        if "parameters" in body:
            description.append("parameters saved")
        self.supervisor.record_activity(
            "control",
            "INFO",
            f"{instrument} P{profile} — {', '.join(description)}.",
            {
                "instrument": instrument,
                "profile": profile,
                "enabled": changed["enabled"],
                "control_revision": state["revision"],
            },
        )
        log_event(
            LOGGER,
            logging.INFO,
            "console.pair_profile.updated",
            instrument=instrument,
            profile=profile,
            enabled=changed["enabled"],
            control_revision=state["revision"],
        )
        return state

    def set_practice_execution(self, body: Mapping[str, Any]) -> Mapping[str, Any]:
        if set(body) != {"enabled"}:
            raise ValueError("execution request must contain only enabled")
        state = self.supervisor.set_practice_execution(body["enabled"])
        log_event(
            LOGGER,
            logging.WARNING,
            "console.practice_execution.updated",
            enabled=state["practice_execution_enabled"],
            control_revision=state["revision"],
        )
        return state

    def set_rule_account(self, body: Mapping[str, Any]) -> Mapping[str, Any]:
        if set(body) != {"account_id"}:
            raise ValueError("account request must contain only account_id")
        state = self.supervisor.set_rule_account(str(body["account_id"]))
        log_event(
            LOGGER,
            logging.WARNING,
            "console.rule_account.updated",
            account_id=_masked_account_id(str(body["account_id"])),
            control_revision=state["revision"],
        )
        return state


def make_handler(application: ConsoleApplication) -> type[BaseHTTPRequestHandler]:
    class ConsoleHandler(BaseHTTPRequestHandler):
        server_version = "QuantBrainConsole/0.1"

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/":
                self._send(application.html(), "text/html; charset=utf-8")
            elif path == "/api/status":
                self._json(HTTPStatus.OK, application.supervisor.public_status())
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_PATCH(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            prefix = "/api/strategies/"
            if path == "/api/execution":
                if not self._authorized():
                    return
                try:
                    body = self._read_json()
                    state = application.set_practice_execution(body)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._json(HTTPStatus.OK, {"control": state})
                return
            if path == "/api/accounts/rule_based":
                if not self._authorized():
                    return
                try:
                    state = application.set_rule_account(self._read_json())
                except (ValueError, json.JSONDecodeError) as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except Exception as exc:
                    self._json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                    return
                self._json(HTTPStatus.OK, {"control": state})
                return
            if path.startswith("/api/pairs/"):
                if not self._authorized():
                    return
                parts = path.strip("/").split("/")
                if (
                    len(parts) != 5
                    or parts[:2] != ["api", "pairs"]
                    or parts[3] != "profiles"
                ):
                    self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                    return
                try:
                    profile = int(parts[4])
                    body = self._read_json()
                    state = application.update_pair_profile(parts[2], profile, body)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._json(HTTPStatus.OK, {"control": state})
                return
            if not path.startswith(prefix):
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            if not self._authorized():
                return
            strategy_id = path[len(prefix) :]
            try:
                body = self._read_json()
                state = application.update_strategy(strategy_id, body)
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._json(HTTPStatus.OK, {"control": state})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            prefix = "/api/run/"
            if not path.startswith(prefix):
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            if not self._authorized():
                return
            try:
                application.supervisor.run_now(path[len(prefix) :])
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._json(HTTPStatus.ACCEPTED, {"status": "scheduled"})

        def _authorized(self) -> bool:
            if not secrets.compare_digest(
                self.headers.get("X-QuantBrain-Control-Token", ""), application.token
            ):
                self._json(HTTPStatus.FORBIDDEN, {"error": "invalid control token"})
                return False
            return True

        def _read_json(self) -> Mapping[str, Any]:
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0]
            if content_type != "application/json":
                raise ValueError("Content-Type must be application/json")
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 65536:
                raise ValueError("request body must be between 1 and 65536 bytes")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, Mapping):
                raise ValueError("request body must be an object")
            return body

        def _json(self, status: HTTPStatus, payload: Mapping[str, Any]) -> None:
            self._send(
                json.dumps(payload, separators=(",", ":")).encode("utf-8"),
                "application/json; charset=utf-8",
                status,
            )

        def _send(
            self,
            body: bytes,
            content_type: str,
            status: HTTPStatus = HTTPStatus.OK,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            LOGGER.debug("console.http " + format, *args)

    return ConsoleHandler


def _required_environment(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required")
    return value


def _enabled(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _runtime_path(environment_name: str, filename: str) -> Path:
    configured = os.getenv(environment_name, "").strip()
    if configured:
        return Path(configured)
    root = Path(
        os.getenv("QB_RUNTIME_DIR", os.getenv("QB_LOG_DIR", "logs")).strip()
    )
    return root / filename


class _InstanceLock:
    def __init__(self, path: Path) -> None:
        self.path = path.expanduser().resolve()
        self.handle = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self.handle.close()
            self.handle = None
            raise ValueError(
                f"another console instance owns {self.path}"
            ) from exc
        self.handle.seek(0)
        self.handle.truncate()
        self.handle.write(str(os.getpid()))
        self.handle.flush()
        os.fchmod(self.handle.fileno(), 0o600)

    def close(self) -> None:
        if self.handle is not None:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None


def build_application() -> ConsoleApplication:
    environment = os.getenv("OANDA_ENVIRONMENT", "practice").strip().lower()
    if environment not in {"practice", "live"}:
        raise ValueError("OANDA_ENVIRONMENT must be practice or live")
    instance_id = os.getenv(
        "QB_INSTANCE_ID", "demo" if environment == "practice" else "live"
    ).strip()
    live_trading_allowed = (
        environment == "live"
        and _enabled("QB_LIVE_TRADING_ALLOWED")
        and os.getenv("QB_LIVE_TRADING_CONFIRMATION", "").strip()
        == "I_UNDERSTAND_LIVE_ORDERS"
    )
    maximum_order_units_text = os.getenv(
        "QB_LIVE_MAX_ORDER_UNITS" if environment == "live" else "QB_MAX_ORDER_UNITS",
        "",
    ).strip()
    maximum_order_units = (
        float(maximum_order_units_text) if maximum_order_units_text else None
    )
    if live_trading_allowed and maximum_order_units is None:
        raise ValueError(
            "QB_LIVE_MAX_ORDER_UNITS is required when live entry trading is allowed"
        )
    account_id = _required_environment("OANDA_ACCOUNT_ID")
    token = _required_environment("OANDA_API_TOKEN")
    timeout = float(os.getenv("QB_OANDA_TIMEOUT_SECONDS", "15"))
    broker = OandaBroker(OandaConfig(account_id, token, environment, True, timeout))
    shadow_broker = OandaBroker(OandaConfig(account_id, token, environment, False, timeout))
    store = StrategyControlStore(
        _runtime_path("QB_CONSOLE_STATE_PATH", "strategy_control.json")
    )
    rule_settings = RuleBasedOandaSettings(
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
        state_path=_runtime_path("QB_RULE_STATE_PATH", "oanda_rule_based_state.json"),
        enabled_profiles=(),
        entry_submission_enabled=False,
    )
    shadow_settings = OandaH3ShadowSettings(
        candle_count=int(os.getenv("QB_H3_SHADOW_CANDLE_COUNT", "5000")),
        incremental_candle_count=int(os.getenv("QB_H3_SHADOW_INCREMENTAL_CANDLE_COUNT", "64")),
        poll_seconds=float(os.getenv("QB_H3_SHADOW_POLL_SECONDS", "300")),
        maximum_signal_lateness_seconds=float(os.getenv("QB_H3_SHADOW_MAX_SIGNAL_LATENESS_SECONDS", "600")),
        maximum_coverage_gap_seconds=float(os.getenv("QB_H3_SHADOW_MAX_COVERAGE_GAP_SECONDS", "900")),
        state_path=_runtime_path("QB_H3_SHADOW_STATE_PATH", "oanda_h3_shadow_state.json"),
    )
    pair_config_path = os.getenv("QB_RULE_PAIR_CONFIG_PATH", "").strip()
    rule_portfolio = (
        load_rule_based_portfolio(pair_config_path) if pair_config_path else None
    )
    return ConsoleApplication(
        PracticeStrategySupervisor(
            broker,
            shadow_broker,
            store,
            rule_settings,
            shadow_settings,
            rule_portfolio,
            performance_state_path=os.getenv(
                "QB_PERFORMANCE_STATE_PATH",
                str(_runtime_path("QB_PERFORMANCE_STATE_PATH", "oanda_performance_state.json")),
            ),
            forward_ledger_path=os.getenv(
                "QB_FORWARD_LEDGER_PATH",
                str(_runtime_path("QB_FORWARD_LEDGER_PATH", "oanda_forward_ledger.jsonl")),
            ),
            performance_poll_seconds=float(
                os.getenv("QB_PERFORMANCE_POLL_SECONDS", "300")
            ),
            performance_bootstrap_transaction_id=(
                os.getenv("QB_PERFORMANCE_BOOTSTRAP_TRANSACTION_ID", "1").strip()
                or None
            ),
            instance_id=instance_id,
            live_trading_allowed=live_trading_allowed,
            maximum_order_units=maximum_order_units,
        )
    )


def _validate_loopback(host: str) -> None:
    if host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise ValueError("the strategy console may bind only to localhost/loopback")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.getenv("QB_CONSOLE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("QB_CONSOLE_PORT", "8765")))
    args = parser.parse_args()
    environment = os.getenv("OANDA_ENVIRONMENT", "practice").strip().lower()
    instance_id = os.getenv(
        "QB_INSTANCE_ID", "demo" if environment == "practice" else "live"
    ).strip()
    set_static_log_context(instance_id=instance_id, environment=environment)
    configure_logging(**logging_settings_from_environment())
    instance_lock = _InstanceLock(
        _runtime_path("QB_INSTANCE_LOCK_PATH", "control_console.lock")
    )
    try:
        _validate_loopback(args.host)
        instance_lock.acquire()
        application = build_application()
        server = ThreadingHTTPServer((args.host, args.port), make_handler(application))
    except (OSError, TypeError, ValueError) as exc:
        log_event(LOGGER, logging.ERROR, "console.configuration.failed", error=str(exc))
        instance_lock.close()
        return 2
    application.supervisor.start()
    log_event(
        LOGGER,
        logging.INFO,
        "console.started",
        url=f"http://{args.host}:{args.port}",
        instance_id=application.supervisor.instance_id,
        environment=application.supervisor.environment,
        entry_submission_enabled=application.supervisor.store.load()[
            "practice_execution_enabled"
        ],
        protective_order_management_enabled=True,
    )
    print(
        f"QuantBrain {application.supervisor.environment} console "
        f"({application.supervisor.instance_id}): http://{args.host}:{args.port}"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        application.supervisor.stop()
        instance_lock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
