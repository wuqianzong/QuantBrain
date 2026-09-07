"""Persistent OANDA account and trade-performance monitoring."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol

from quantbrain.observability import log_event


LOGGER = logging.getLogger("quantbrain.performance")


class PerformanceBroker(Protocol):
    name: str

    def get_account_summary(self) -> Mapping[str, Any]: ...

    def get_transactions_since(self, transaction_id: str) -> Mapping[str, Any]: ...


@dataclass
class PerformanceState:
    last_transaction_id: str | None = None
    peak_nav: float | None = None


class OandaPerformanceMonitor:
    """Periodically record equity, drawdown, exposure, and trade outcomes."""

    def __init__(
        self,
        broker: PerformanceBroker,
        *,
        state_path: str | Path,
        poll_seconds: float = 300.0,
    ) -> None:
        if poll_seconds <= 0:
            raise ValueError("performance poll interval must be positive")
        self.broker = broker
        self.state_path = Path(state_path).expanduser().resolve()
        self.poll_seconds = poll_seconds
        self.state = self._load_state()
        self._last_capture_monotonic: float | None = None

    def capture(self, *, force: bool = False) -> bool:
        now = time.monotonic()
        if (
            not force
            and self._last_capture_monotonic is not None
            and now - self._last_capture_monotonic < self.poll_seconds
        ):
            return False

        account = self.broker.get_account_summary()
        nav = _number(account.get("NAV"))
        if nav is not None:
            self.state.peak_nav = max(self.state.peak_nav or nav, nav)
        drawdown = (self.state.peak_nav - nav) if nav is not None and self.state.peak_nav else None
        drawdown_percent = (
            drawdown / self.state.peak_nav * 100.0
            if drawdown is not None and self.state.peak_nav
            else None
        )
        log_event(
            LOGGER,
            logging.INFO,
            "performance.account.snapshot",
            broker=self.broker.name,
            currency=account.get("currency"),
            balance=_number(account.get("balance")),
            nav=nav,
            unrealized_pl=_number(account.get("unrealizedPL")),
            cumulative_pl=_number(account.get("pl")),
            resettable_pl=_number(account.get("resettablePL")),
            financing=_number(account.get("financing")),
            commission=_number(account.get("commission")),
            margin_used=_number(account.get("marginUsed")),
            margin_available=_number(account.get("marginAvailable")),
            margin_closeout_percent=_number(account.get("marginCloseoutPercent")),
            position_value=_number(account.get("positionValue")),
            open_trade_count=_integer(account.get("openTradeCount")),
            open_position_count=_integer(account.get("openPositionCount")),
            pending_order_count=_integer(account.get("pendingOrderCount")),
            peak_nav=self.state.peak_nav,
            nav_drawdown=drawdown,
            nav_drawdown_percent=drawdown_percent,
        )

        latest_id = str(account.get("lastTransactionID", "")).strip() or None
        if self.state.last_transaction_id is None:
            self.state.last_transaction_id = latest_id
            log_event(
                LOGGER,
                logging.INFO,
                "performance.transaction_tracking.initialized",
                broker=self.broker.name,
                last_transaction_id=latest_id,
            )
        else:
            self._capture_transactions(self.state.last_transaction_id)

        self._save_state()
        self._last_capture_monotonic = now
        return True

    def _capture_transactions(self, since_id: str) -> None:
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
            log_event(
                LOGGER,
                logging.INFO,
                "performance.transaction.recorded",
                broker=self.broker.name,
                transaction_id=transaction.get("id"),
                transaction_type=transaction.get("type"),
                transaction_time=transaction.get("time"),
                client_order_id=transaction.get("clientOrderID"),
                order_id=transaction.get("orderID"),
                instrument=transaction.get("instrument"),
                reason=transaction.get("reason"),
                units=_number(transaction.get("units")),
                price=_number(transaction.get("price")),
                realized_pl=transaction_pl,
                financing=transaction_financing,
                commission=transaction_commission,
                account_balance=_number(transaction.get("accountBalance")),
                trade_opened=_trade_summary(transaction.get("tradeOpened")),
                trade_reduced=_trade_summary(transaction.get("tradeReduced")),
                trades_closed=[
                    _trade_summary(item)
                    for item in transaction.get("tradesClosed", [])
                    if isinstance(item, Mapping)
                ],
            )
        latest_id = str(response.get("lastTransactionID", "")).strip()
        if latest_id:
            self.state.last_transaction_id = latest_id
        log_event(
            LOGGER,
            logging.INFO,
            "performance.transactions.completed",
            broker=self.broker.name,
            since_transaction_id=since_id,
            last_transaction_id=self.state.last_transaction_id,
            transaction_count=len(transactions),
            realized_pl_delta=realized_pl,
            financing_delta=financing,
            commission_delta=commission,
        )

    def _load_state(self) -> PerformanceState:
        if not self.state_path.exists():
            return PerformanceState()
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            return PerformanceState(
                last_transaction_id=payload.get("last_transaction_id"),
                peak_nav=_number(payload.get("peak_nav")),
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
            "version": 1,
            "last_transaction_id": self.state.last_transaction_id,
            "peak_nav": self.state.peak_nav,
        }
        temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.state_path)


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
