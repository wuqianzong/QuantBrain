"""Persistent OANDA account and trade-performance monitoring."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from quantbrain.fileio import replace_file
from quantbrain.observability import log_event


LOGGER = logging.getLogger("quantbrain.performance")


class PerformanceBroker(Protocol):
    name: str

    def get_account_summary(self) -> Mapping[str, Any]: ...

    def get_transactions_since(self, transaction_id: str) -> Mapping[str, Any]: ...

    def get_open_trades(self) -> list[Mapping[str, Any]]: ...


@dataclass
class PerformanceState:
    last_transaction_id: str | None = None
    peak_nav: float | None = None
    trade_contexts: dict[str, dict[str, Any]] | None = None
    order_contexts: dict[str, dict[str, Any]] | None = None


class OandaPerformanceMonitor:
    """Periodically record equity, drawdown, exposure, and trade outcomes."""

    def __init__(
        self,
        broker: PerformanceBroker,
        *,
        state_path: str | Path,
        poll_seconds: float = 300.0,
        account_key: str = "default",
        instance_id: str = "default",
        environment: str = "practice",
        ledger_path: str | Path | None = None,
        bootstrap_transaction_id: str | None = None,
    ) -> None:
        if poll_seconds <= 0:
            raise ValueError("performance poll interval must be positive")
        self.broker = broker
        self.state_path = Path(state_path).expanduser().resolve()
        self.poll_seconds = poll_seconds
        self.account_key = account_key
        self.instance_id = instance_id
        self.environment = environment
        self.ledger_path = (
            Path(ledger_path).expanduser().resolve() if ledger_path is not None else None
        )
        self.bootstrap_transaction_id = bootstrap_transaction_id
        self.state = self._load_state()
        if self.state.trade_contexts is None:
            self.state.trade_contexts = {}
        if self.state.order_contexts is None:
            self.state.order_contexts = {}
        self._last_capture_monotonic: float | None = None
        self.last_capture_at: str | None = None
        self.last_error: str | None = None
        # Optional hook called with each recorded transaction (for operator
        # notifications). It must not be able to break transaction capture.
        self.on_transaction: Callable[[Mapping[str, Any]], None] | None = None
        self.currency: str | None = None

    def register_actions(
        self,
        actions: list[Mapping[str, Any]],
        strategy_context: Mapping[str, Any],
    ) -> None:
        """Persist signal and exit decisions before transaction polling."""

        changed = False
        for action in actions:
            kind = action.get("kind")
            if kind == "ENTRY" and action.get("client_order_id"):
                client_id = str(action["client_order_id"])
                instrument = action.get("instrument")
                profile = _integer(action.get("profile"))
                self.state.order_contexts[client_id] = {
                    **dict(action),
                    "control_revision": strategy_context.get("control_revision"),
                    "parameter_hash": strategy_context.get("parameter_hash"),
                    "parameter_snapshot": _parameter_snapshot(
                        strategy_context, instrument, profile
                    ),
                    "recorded_at": _utc_now(),
                }
                changed = True
            elif kind in {"EXIT_CLOSE", "EXIT_REPLACE"} and action.get("trade_id"):
                trade_context = self.state.trade_contexts.get(str(action["trade_id"]))
                if trade_context is not None:
                    trade_context.update(
                        {
                            "last_exit_kind": kind,
                            "last_exit_reason": action.get("reason"),
                            "last_exit_decision_at": _utc_now(),
                            "last_stop_loss": action.get("stop_loss"),
                            "last_take_profit": action.get("take_profit"),
                        }
                    )
                    changed = True
        if changed:
            self._save_state()

    def capture(
        self,
        *,
        force: bool = False,
        strategy_context: Mapping[str, Any] | None = None,
    ) -> bool:
        now = time.monotonic()
        if (
            not force
            and self._last_capture_monotonic is not None
            and now - self._last_capture_monotonic < self.poll_seconds
        ):
            return False

        account = self.broker.get_account_summary()
        self.currency = account.get("currency") or self.currency
        captured_at = _utc_now()
        nav = _number(account.get("NAV"))
        if nav is not None:
            self.state.peak_nav = max(self.state.peak_nav or nav, nav)
        drawdown = (self.state.peak_nav - nav) if nav is not None and self.state.peak_nav else None
        drawdown_percent = (
            drawdown / self.state.peak_nav * 100.0
            if drawdown is not None and self.state.peak_nav
            else None
        )
        snapshot = {
            "event": "performance.account.snapshot",
            "timestamp": captured_at,
            "broker": self.broker.name,
            "instance_id": self.instance_id,
            "environment": self.environment,
            "account_key": self.account_key,
            "currency": account.get("currency"),
            "balance": _number(account.get("balance")),
            "nav": nav,
            "unrealized_pl": _number(account.get("unrealizedPL")),
            "cumulative_pl": _number(account.get("pl")),
            "resettable_pl": _number(account.get("resettablePL")),
            "financing": _number(account.get("financing")),
            "commission": _number(account.get("commission")),
            "margin_used": _number(account.get("marginUsed")),
            "margin_available": _number(account.get("marginAvailable")),
            "margin_closeout_percent": _number(account.get("marginCloseoutPercent")),
            "position_value": _number(account.get("positionValue")),
            "open_trade_count": _integer(account.get("openTradeCount")),
            "open_position_count": _integer(account.get("openPositionCount")),
            "pending_order_count": _integer(account.get("pendingOrderCount")),
            "peak_nav": self.state.peak_nav,
            "nav_drawdown": drawdown,
            "nav_drawdown_percent": drawdown_percent,
            "control_revision": (strategy_context or {}).get("control_revision"),
            "parameter_hash": (strategy_context or {}).get("parameter_hash"),
        }
        log_event(
            LOGGER,
            logging.INFO,
            "performance.account.snapshot",
            **{key: value for key, value in snapshot.items() if key not in {"event", "timestamp"}},
        )
        self._append_ledger(snapshot)

        latest_id = str(account.get("lastTransactionID", "")).strip() or None
        if self.state.last_transaction_id is None:
            if self.bootstrap_transaction_id:
                self._capture_transactions(
                    self.bootstrap_transaction_id, strategy_context or {}
                )
            else:
                self.state.last_transaction_id = latest_id
                log_event(
                    LOGGER,
                    logging.INFO,
                    "performance.transaction_tracking.initialized",
                    broker=self.broker.name,
                    account_key=self.account_key,
                    last_transaction_id=latest_id,
                )
        else:
            self._capture_transactions(
                self.state.last_transaction_id, strategy_context or {}
            )

        self._capture_open_trade_snapshots(strategy_context or {}, captured_at)

        self._save_state()
        self._last_capture_monotonic = now
        self.last_capture_at = captured_at
        self.last_error = None
        return True

    def _capture_transactions(
        self, since_id: str, strategy_context: Mapping[str, Any]
    ) -> None:
        response = self.broker.get_transactions_since(since_id)
        transactions = response.get("transactions", [])
        realized_pl = 0.0
        financing = 0.0
        commission = 0.0
        for transaction in transactions:
            if not isinstance(transaction, Mapping):
                continue
            transaction_pl = _number(transaction.get("pl")) or 0.0
            transaction_financing = _number(transaction.get("financing")) or 0.0
            transaction_commission = _number(transaction.get("commission")) or 0.0
            realized_pl += transaction_pl
            financing += transaction_financing
            commission += transaction_commission
            opened = _trade_summary(transaction.get("tradeOpened"))
            reduced = _trade_summary(transaction.get("tradeReduced"))
            closed = [
                _trade_summary(item)
                for item in transaction.get("tradesClosed", [])
                if isinstance(item, Mapping)
            ]
            closed = [item for item in closed if item is not None]
            client_order_id = transaction.get("clientOrderID")
            order_context = (
                self.state.order_contexts.get(str(client_order_id))
                if client_order_id is not None
                else None
            )
            linked = self._linked_trade_context(opened, reduced, closed)
            profile = _profile_from_client_order_id(client_order_id)
            if profile is None and order_context is not None:
                profile = _integer(order_context.get("profile"))
            if profile is None and linked is not None:
                profile = _integer(linked.get("profile"))
            strategy_id = (
                f"oanda_rule_profile_{profile}" if profile in {1, 2} else None
            )
            if strategy_id is None and linked is not None:
                strategy_id = linked.get("strategy_id")
            instrument = transaction.get("instrument")
            if not instrument and linked is not None:
                instrument = linked.get("instrument")
            parameter_hash = (
                linked.get("parameter_hash")
                if linked is not None
                else (
                    order_context.get("parameter_hash")
                    if order_context is not None
                    else strategy_context.get("parameter_hash")
                )
            )
            control_revision = (
                linked.get("control_revision")
                if linked is not None
                else (
                    order_context.get("control_revision")
                    if order_context is not None
                    else strategy_context.get("control_revision")
                )
            )
            entry_client_order_id = (
                linked.get("entry_client_order_id")
                if linked is not None
                else client_order_id
            )
            parameter_snapshot = (
                linked.get("parameter_snapshot")
                if linked is not None
                else (
                    order_context.get("parameter_snapshot")
                    if order_context is not None
                    else _parameter_snapshot(strategy_context, instrument, profile)
                )
            )
            action_context = linked or order_context or {}
            signal_price = _number(action_context.get("signal_price"))
            fill_price = _number(transaction.get("price"))
            transaction_units = _number(transaction.get("units"))
            side = action_context.get("side") or _side_from_units(transaction_units)
            record = {
                "event": "performance.transaction.recorded",
                "timestamp": _utc_now(),
                "broker": self.broker.name,
                "instance_id": self.instance_id,
                "environment": self.environment,
                "account_key": self.account_key,
                "transaction_id": transaction.get("id"),
                "transaction_type": transaction.get("type"),
                "transaction_time": transaction.get("time"),
                "client_order_id": client_order_id,
                "entry_client_order_id": entry_client_order_id,
                "order_id": transaction.get("orderID"),
                "instrument": instrument,
                "profile": profile,
                "slot": _slot_from_client_order_id(entry_client_order_id),
                "strategy_id": strategy_id,
                "strategy_transaction": profile in {1, 2},
                "control_revision": control_revision,
                "parameter_hash": parameter_hash,
                "parameter_snapshot": parameter_snapshot,
                "reason": transaction.get("reason"),
                "units": transaction_units,
                "price": fill_price,
                "side": side,
                "signal_price": signal_price,
                "slippage_price": _signed_slippage(side, signal_price, fill_price),
                "signal_stop_distance": _number(
                    action_context.get("signal_stop_distance")
                ),
                "signal_target_distance": _number(
                    action_context.get("signal_target_distance")
                ),
                "signal_h4_bar": action_context.get("signal_h4_bar"),
                "signal_reason": action_context.get("signal_reason"),
                "entry_time": (linked or {}).get("entry_time")
                or (transaction.get("time") if opened else None),
                "entry_price": _number((linked or {}).get("entry_price"))
                or ((opened or {}).get("price") if opened else None),
                "last_exit_kind": (linked or {}).get("last_exit_kind"),
                "last_exit_reason": (linked or {}).get("last_exit_reason"),
                "realized_pl": transaction_pl,
                "financing": transaction_financing,
                "commission": transaction_commission,
                "net_after_costs": (
                    transaction_pl + transaction_financing + transaction_commission
                ),
                "account_balance": _number(transaction.get("accountBalance")),
                "trade_opened": opened,
                "trade_reduced": reduced,
                "trades_closed": closed,
            }
            log_event(
                LOGGER,
                logging.INFO,
                "performance.transaction.recorded",
                **{key: value for key, value in record.items() if key not in {"event", "timestamp"}},
            )
            self._append_ledger(record)
            if self.on_transaction is not None:
                try:
                    self.on_transaction(record)
                except Exception as exc:  # noqa: BLE001 - notifications never break capture
                    log_event(
                        LOGGER,
                        logging.WARNING,
                        "performance.transaction_hook.failed",
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
            if opened and opened.get("trade_id"):
                trade_id = str(opened["trade_id"])
                self.state.trade_contexts[trade_id] = {
                    "instrument": instrument,
                    "profile": profile,
                    "strategy_id": strategy_id,
                    "entry_client_order_id": client_order_id,
                    "parameter_hash": parameter_hash,
                    "parameter_snapshot": parameter_snapshot,
                    "control_revision": control_revision,
                    "entry_time": transaction.get("time"),
                    "entry_price": opened.get("price") or _number(transaction.get("price")),
                    "units": opened.get("units") or _number(transaction.get("units")),
                    "side": (order_context or {}).get("side")
                    or _side_from_units(opened.get("units")),
                    "signal_price": _number((order_context or {}).get("signal_price")),
                    "signal_stop_distance": _number(
                        (order_context or {}).get("signal_stop_distance")
                    ),
                    "signal_target_distance": _number(
                        (order_context or {}).get("signal_target_distance")
                    ),
                    "signal_h4_bar": (order_context or {}).get("signal_h4_bar"),
                    "signal_reason": (order_context or {}).get("signal_reason"),
                }
                if client_order_id is not None:
                    self.state.order_contexts.pop(str(client_order_id), None)
            for item in closed:
                trade_id = item.get("trade_id")
                if trade_id is not None:
                    self.state.trade_contexts.pop(str(trade_id), None)
        latest_id = str(response.get("lastTransactionID", "")).strip()
        if latest_id:
            self.state.last_transaction_id = latest_id
        log_event(
            LOGGER,
            logging.INFO,
            "performance.transactions.completed",
            broker=self.broker.name,
            account_key=self.account_key,
            since_transaction_id=since_id,
            last_transaction_id=self.state.last_transaction_id,
            transaction_count=len(transactions),
            realized_pl_delta=realized_pl,
            financing_delta=financing,
            commission_delta=commission,
        )

    def _capture_open_trade_snapshots(
        self, strategy_context: Mapping[str, Any], captured_at: str
    ) -> None:
        getter = getattr(self.broker, "get_open_trades", None)
        if getter is None:
            return
        for trade in getter():
            if not isinstance(trade, Mapping) or trade.get("id") is None:
                continue
            trade_id = str(trade["id"])
            context = self.state.trade_contexts.get(trade_id, {})
            instrument = trade.get("instrument") or context.get("instrument")
            profile = _integer(context.get("profile")) or _profile_from_trade(trade)
            parameter_snapshot = context.get("parameter_snapshot") or _parameter_snapshot(
                strategy_context, instrument, profile
            )
            record = {
                "event": "performance.trade.snapshot",
                "timestamp": captured_at,
                "broker": self.broker.name,
                "instance_id": self.instance_id,
                "environment": self.environment,
                "account_key": self.account_key,
                "trade_id": trade_id,
                "instrument": instrument,
                "profile": profile,
                "strategy_id": (
                    f"oanda_rule_profile_{profile}" if profile in {1, 2} else None
                ),
                "strategy_trade": profile in {1, 2},
                "entry_client_order_id": context.get("entry_client_order_id"),
                "control_revision": context.get("control_revision")
                or strategy_context.get("control_revision"),
                "parameter_hash": context.get("parameter_hash")
                or strategy_context.get("parameter_hash"),
                "parameter_snapshot": parameter_snapshot,
                "open_time": trade.get("openTime") or context.get("entry_time"),
                "entry_price": _number(trade.get("price"))
                or _number(context.get("entry_price")),
                "current_units": _number(trade.get("currentUnits")),
                "side": _side_from_units(_number(trade.get("currentUnits"))),
                "initial_units": _number(trade.get("initialUnits")),
                "unrealized_pl": _number(trade.get("unrealizedPL")),
                "realized_pl": _number(trade.get("realizedPL")),
                "financing": _number(trade.get("financing")),
                "margin_used": _number(trade.get("marginUsed")),
                "stop_loss": _nested_number(trade, "stopLossOrder", "price"),
                "take_profit": _nested_number(trade, "takeProfitOrder", "price"),
                "trailing_stop": _nested_number(
                    trade, "trailingStopLossOrder", "distance"
                ),
                "last_exit_kind": context.get("last_exit_kind"),
                "last_exit_reason": context.get("last_exit_reason"),
            }
            log_event(
                LOGGER,
                logging.INFO,
                "performance.trade.snapshot",
                **{
                    key: value
                    for key, value in record.items()
                    if key not in {"event", "timestamp"}
                },
            )
            self._append_ledger(record)

    def _load_state(self) -> PerformanceState:
        if not self.state_path.exists():
            return PerformanceState()
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            return PerformanceState(
                last_transaction_id=payload.get("last_transaction_id"),
                peak_nav=_number(payload.get("peak_nav")),
                trade_contexts=(
                    dict(payload.get("trade_contexts", {}))
                    if isinstance(payload.get("trade_contexts", {}), Mapping)
                    else {}
                ),
                order_contexts=(
                    dict(payload.get("order_contexts", {}))
                    if isinstance(payload.get("order_contexts", {}), Mapping)
                    else {}
                ),
            )
        except (OSError, ValueError, TypeError) as exc:
            log_event(
                LOGGER,
                logging.WARNING,
                "performance.state.invalid",
                state_path=str(self.state_path),
                error=str(exc),
            )
            return PerformanceState()

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        payload = {
            "version": 2,
            "last_transaction_id": self.state.last_transaction_id,
            "peak_nav": self.state.peak_nav,
            "trade_contexts": self.state.trade_contexts,
            "order_contexts": self.state.order_contexts,
        }
        temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        replace_file(temporary, self.state_path)

    def _linked_trade_context(
        self,
        opened: Mapping[str, Any] | None,
        reduced: Mapping[str, Any] | None,
        closed: list[Mapping[str, Any]],
    ) -> Mapping[str, Any] | None:
        for item in [*closed, reduced, opened]:
            if not isinstance(item, Mapping) or item.get("trade_id") is None:
                continue
            context = self.state.trade_contexts.get(str(item["trade_id"]))
            if context is not None:
                return context
        return None

    def _append_ledger(self, record: Mapping[str, Any]) -> None:
        if self.ledger_path is None:
            return
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(record), sort_keys=True, separators=(",", ":")))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _profile_from_client_order_id(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.search(r"(?:^|-)p([12])(?:-|$)", value.lower())
    return int(match.group(1)) if match else None


def _slot_from_client_order_id(value: Any) -> int:
    if isinstance(value, str) and "-s2-" in value.lower():
        return 2
    return 1


def _profile_from_trade(trade: Mapping[str, Any]) -> int | None:
    extensions = trade.get("clientExtensions")
    if not isinstance(extensions, Mapping):
        return None
    text = " ".join(str(extensions.get(key) or "") for key in ("id", "tag", "comment"))
    match = re.search(r"(?:^|[|;,_ -])p(?:rofile)?[=:_ -]?([12])(?:$|[|;,_ -])", text, re.I)
    if match:
        return int(match.group(1))
    if "73834" in text:
        return 1
    if "63834" in text:
        return 2
    return None


def _signed_slippage(
    side: Any, signal_price: float | None, fill_price: float | None
) -> float | None:
    if signal_price is None or fill_price is None:
        return None
    if side == "BUY":
        return fill_price - signal_price
    if side == "SELL":
        return signal_price - fill_price
    return None


def _side_from_units(units: float | None) -> str | None:
    if units is None or units == 0:
        return None
    return "BUY" if units > 0 else "SELL"


def _parameter_snapshot(
    strategy_context: Mapping[str, Any], instrument: Any, profile: int | None
) -> Mapping[str, Any] | None:
    if not isinstance(instrument, str) or profile not in {1, 2}:
        return None
    pairs = strategy_context.get("pair_profiles")
    if not isinstance(pairs, Mapping):
        return None
    pair = pairs.get(instrument)
    if not isinstance(pair, Mapping):
        return None
    value = pair.get(f"profile_{profile}")
    return dict(value) if isinstance(value, Mapping) else None


def _number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None else None


def _nested_number(value: Mapping[str, Any], key: str, nested_key: str) -> float | None:
    nested = value.get(key)
    return _number(nested.get(nested_key)) if isinstance(nested, Mapping) else None


def _trade_summary(value: Any) -> Mapping[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    return {
        "trade_id": value.get("tradeID"),
        "units": _number(value.get("units")),
        "realized_pl": _number(value.get("realizedPL")),
        "financing": _number(value.get("financing")),
        "price": _number(value.get("price")),
    }
