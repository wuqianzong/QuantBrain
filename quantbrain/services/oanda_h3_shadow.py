"""Orderless forward shadow runner for the frozen OANDA H3 portfolio.

This service intentionally has no order-submission path.  It reconstructs the
research candle contract from OANDA M15 bid/ask bars, records paper entries,
applies the broker-side stop convention and production RSI exit policy, and
persists enough state to resume safely after a restart.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

from quantbrain.brokers.oanda import OandaBroker, OandaConfig
from quantbrain.domain import Candle, OrderSide
from quantbrain.fileio import replace_file
from quantbrain.market.indicators import atr, bollinger_bands, rsi
from quantbrain.observability import (
    configure_logging,
    log_event,
    logging_settings_from_environment,
    reset_log_context,
    set_log_context,
)
from quantbrain.strategies.profile5 import (
    PROFILE5_BOLLINGER_DEVIATIONS,
    PROFILE5_BOLLINGER_PERIOD,
    profile5_breakout_side,
)
from quantbrain.strategies.profile5_h3_exit import (
    H3ExitAction,
    H3RunnerState,
    H3_RUNNER_RSI_PERIOD,
    H3_RUNNER_RSI_WINDOW,
    H3_RUNNER_STOP_ATR,
    evaluate_completed_m15,
)


LOGGER = logging.getLogger("quantbrain.oanda_h3_shadow")
SHADOW_SCHEMA_VERSION = 1
SHADOW_STRATEGY_ID = "oanda_profile5_h3_uncapped_shadow_v1"
FROZEN_INSTRUMENTS = ("EUR_USD", "USD_JPY")
M15_PER_H3 = 12
DEFAULT_MAXIMUM_COVERAGE_GAP_SECONDS = 900.0


def _empty_monitor_state() -> dict[str, Any]:
    return {
        "continuous_since": None,
        "last_success_at": None,
        "cycle_count": 0,
        "maximum_allowed_gap_seconds": None,
        "coverage_interruptions": [],
    }


def _utc_iso(value: pd.Timestamp | datetime | str) -> str:
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("UTC")
    else:
        timestamp = timestamp.tz_convert("UTC")
    return timestamp.isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class ShadowSignal:
    side: OrderSide
    signal_time: str
    decision_time: str
    signal_open: float
    signal_close: float
    signal_band: float
    entry_atr: float


@dataclass
class ShadowPosition:
    instrument: str
    side: str
    signal_time: str
    decision_time: str
    opened_at: str
    signal_open: float
    signal_close: float
    signal_band: float
    entry_bid: float
    entry_ask: float
    entry_price: float
    entry_atr: float
    stop_loss: float
    highest_checkpoint: int = 0

    def runner_state(self) -> H3RunnerState:
        return H3RunnerState(
            side=OrderSide(self.side),
            entry_price=self.entry_price,
            entry_atr=self.entry_atr,
            highest_checkpoint=self.highest_checkpoint,
        )


def aggregate_completed_m15_to_utc_h3(candles: Sequence[Candle]) -> list[Candle]:
    """Aggregate only exact 12-bar UTC H3 buckets, matching the research data."""

    grouped: dict[pd.Timestamp, list[tuple[pd.Timestamp, Candle]]] = {}
    for candle in candles:
        if not candle.complete:
            continue
        timestamp = pd.Timestamp(candle.time)
        if timestamp.tzinfo is None:
            timestamp = timestamp.tz_localize("UTC")
        else:
            timestamp = timestamp.tz_convert("UTC")
        bucket = timestamp.floor("3h")
        grouped.setdefault(bucket, []).append((timestamp, candle))

    output: list[Candle] = []
    for bucket, members in sorted(grouped.items()):
        members.sort(key=lambda item: item[0])
        expected = [bucket + pd.Timedelta(minutes=15 * index) for index in range(M15_PER_H3)]
        if len(members) != M15_PER_H3 or [item[0] for item in members] != expected:
            continue
        bars = [item[1] for item in members]
        output.append(
            Candle(
                time=_utc_iso(bucket),
                open=bars[0].open,
                high=max(item.high for item in bars),
                low=min(item.low for item in bars),
                close=bars[-1].close,
                volume=sum(item.volume for item in bars),
                complete=True,
            )
        )
    return output


def latest_frozen_h3_signal(h3_bid: Sequence[Candle]) -> ShadowSignal | None:
    if len(h3_bid) < 100:
        raise ValueError("at least 100 complete H3 bid candles are required")
    closes = [item.close for item in h3_bid]
    upper, _, lower = bollinger_bands(
        closes, PROFILE5_BOLLINGER_PERIOD, PROFILE5_BOLLINGER_DEVIATIONS
    )
    atr_values = atr(
        [item.high for item in h3_bid],
        [item.low for item in h3_bid],
        closes,
        14,
    )
    signal = h3_bid[-1]
    if upper[-1] is None or lower[-1] is None or atr_values[-1] is None:
        return None
    side = profile5_breakout_side(
        signal.open,
        signal.close,
        float(upper[-1]),
        float(lower[-1]),
    )
    if side is None or float(atr_values[-1]) <= 0:
        return None
    signal_time = pd.Timestamp(signal.time)
    return ShadowSignal(
        side=side,
        signal_time=_utc_iso(signal_time),
        decision_time=_utc_iso(signal_time + pd.Timedelta(hours=3)),
        signal_open=signal.open,
        signal_close=signal.close,
        signal_band=float(upper[-1] if side is OrderSide.BUY else lower[-1]),
        entry_atr=float(atr_values[-1]),
    )


class ShadowStateStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            now = _utc_iso(datetime.now(timezone.utc))
            return {
                "schema_version": SHADOW_SCHEMA_VERSION,
                "strategy_id": SHADOW_STRATEGY_ID,
                "created_at": now,
                "updated_at": now,
                "instruments": {},
                "closed_trades": [],
                "skipped_signals": [],
                "checkpoints": [],
                "financing_snapshots": [],
                "monitor": _empty_monitor_state(),
                "operational_errors": [],
                "portfolio_marks": [],
            }
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != SHADOW_SCHEMA_VERSION:
            raise ValueError("unsupported H3 shadow state schema")
        if payload.get("strategy_id") != SHADOW_STRATEGY_ID:
            raise ValueError("H3 shadow state belongs to a different strategy")
        if not isinstance(payload.get("instruments"), dict):
            raise ValueError("invalid H3 shadow instrument state")
        payload.setdefault("closed_trades", [])
        payload.setdefault("skipped_signals", [])
        payload.setdefault("checkpoints", [])
        payload.setdefault("financing_snapshots", [])
        payload.setdefault("monitor", _empty_monitor_state())
        payload.setdefault("operational_errors", [])
        payload.setdefault("portfolio_marks", [])
        return payload

    def save(self, state: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(state)
        payload["updated_at"] = _utc_iso(datetime.now(timezone.utc))
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        serialized = json.dumps(payload, indent=2) + "\n"
        temporary.write_text(serialized, encoding="utf-8")
        replace_file(temporary, self.path)
        self._append_audit_record(
            payload["updated_at"], hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        )

    @property
    def audit_path(self) -> Path:
        return self.path.with_suffix(".audit.jsonl")

    @staticmethod
    def _record_digest(record: Mapping[str, Any]) -> str:
        canonical = json.dumps(
            dict(record), sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def _last_audit_record(self) -> Mapping[str, Any] | None:
        if not self.audit_path.exists() or self.audit_path.stat().st_size == 0:
            return None
        with self.audit_path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - 8192))
            lines = [line for line in handle.read().splitlines() if line.strip()]
        if not lines:
            return None
        result = json.loads(lines[-1].decode("utf-8"))
        if not isinstance(result, dict):
            raise ValueError("invalid H3 shadow audit tail")
        return result

    def _append_audit_record(self, observed_at: str, state_sha256: str) -> None:
        previous = self._last_audit_record()
        core = {
            "schema_version": 1,
            "sequence": int(previous["sequence"]) + 1 if previous else 1,
            "observed_at": observed_at,
            "state_sha256": state_sha256,
            "previous_record_sha256": (
                str(previous["record_sha256"]) if previous else None
            ),
        }
        record = {**core, "record_sha256": self._record_digest(core)}
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


@dataclass(frozen=True)
class OandaH3ShadowSettings:
    instruments: tuple[str, ...] = FROZEN_INSTRUMENTS
    candle_count: int = 5000
    incremental_candle_count: int = 64
    poll_seconds: float = 300.0
    maximum_signal_lateness_seconds: float = 600.0
    maximum_coverage_gap_seconds: float = DEFAULT_MAXIMUM_COVERAGE_GAP_SECONDS
    state_path: Path = Path("logs/oanda_h3_shadow_state.json")

    def __post_init__(self) -> None:
        if self.instruments != FROZEN_INSTRUMENTS:
            raise ValueError(
                "the frozen shadow portfolio must be exactly EUR_USD,USD_JPY"
            )
        if self.candle_count < 1500 or self.candle_count > 5000:
            raise ValueError("candle_count must be between 1500 and 5000")
        if self.incremental_candle_count < 2 or self.incremental_candle_count > 500:
            raise ValueError("incremental_candle_count must be between 2 and 500")
        if self.poll_seconds <= 0:
            raise ValueError("poll_seconds must be positive")
        if self.maximum_signal_lateness_seconds <= 0:
            raise ValueError("maximum signal lateness must be positive")
        if self.maximum_coverage_gap_seconds < self.poll_seconds * 2.0:
            raise ValueError(
                "maximum coverage gap must be at least twice the poll interval"
            )


class OandaH3ShadowTrader:
    """Read market data and maintain paper positions; never submit broker orders."""

    def __init__(
        self,
        broker: OandaBroker,
        settings: OandaH3ShadowSettings | None = None,
    ) -> None:
        if broker.config.allow_order_submission:
            raise ValueError("shadow broker configuration must disable order submission")
        self.broker = broker
        self.settings = settings or OandaH3ShadowSettings()
        self.store = ShadowStateStore(self.settings.state_path)
        self._market_cache: dict[str, tuple[list[Candle], list[Candle]]] = {}

    def _record_successful_cycle(
        self,
        state: dict[str, Any],
        instrument_results: Mapping[str, Any],
        observed_at: datetime | pd.Timestamp | str | None = None,
    ) -> None:
        now = pd.Timestamp(observed_at or datetime.now(timezone.utc))
        if now.tzinfo is None:
            now = now.tz_localize("UTC")
        else:
            now = now.tz_convert("UTC")
        now_iso = _utc_iso(now)
        monitor = state.setdefault("monitor", _empty_monitor_state())
        last_success = monitor.get("last_success_at")
        interrupted = False
        if last_success is None:
            monitor["continuous_since"] = now_iso
        else:
            gap_seconds = (now - pd.Timestamp(last_success)).total_seconds()
            if gap_seconds < 0 or gap_seconds > self.settings.maximum_coverage_gap_seconds:
                monitor.setdefault("coverage_interruptions", []).append(
                    {
                        "previous_success_at": last_success,
                        "resumed_at": now_iso,
                        "gap_seconds": gap_seconds,
                    }
                )
                monitor["coverage_interruptions"] = monitor[
                    "coverage_interruptions"
                ][-1000:]
                monitor["continuous_since"] = now_iso
                interrupted = True
        monitor["last_success_at"] = now_iso
        monitor["cycle_count"] = int(monitor.get("cycle_count", 0)) + 1
        monitor["maximum_allowed_gap_seconds"] = (
            self.settings.maximum_coverage_gap_seconds
        )
        monitor["latest_complete_m15"] = {
            instrument: result["latest_complete_m15"]
            for instrument, result in instrument_results.items()
        }
        for error in state.setdefault("operational_errors", []):
            if error.get("resolved_at") is None:
                error["resolved_at"] = now_iso
        if interrupted:
            log_event(
                LOGGER,
                logging.WARNING,
                "shadow.coverage.interrupted",
                strategy_id=SHADOW_STRATEGY_ID,
                continuous_since=now_iso,
                previous_success_at=last_success,
                maximum_allowed_gap_seconds=self.settings.maximum_coverage_gap_seconds,
            )

    def _record_failed_cycle(self, cycle_id: str, exc: Exception) -> None:
        try:
            state = self.store.load()
            state.setdefault("operational_errors", []).append(
                {
                    "cycle_id": cycle_id,
                    "occurred_at": _utc_iso(datetime.now(timezone.utc)),
                    "error_type": type(exc).__name__,
                    "resolved_at": None,
                }
            )
            state["operational_errors"] = state["operational_errors"][-1000:]
            self.store.save(state)
        except Exception:
            log_event(
                LOGGER,
                logging.ERROR,
                "shadow.failure_record.failed",
                exc_info=True,
                strategy_id=SHADOW_STRATEGY_ID,
                cycle_id=cycle_id,
            )

    @staticmethod
    def _record_portfolio_mark(
        state: dict[str, Any],
        market: Mapping[str, tuple[Candle, Candle]],
        observed_at: datetime | pd.Timestamp | str | None = None,
    ) -> None:
        now = pd.Timestamp(
            observed_at if observed_at is not None else datetime.now(timezone.utc)
        )
        instruments: dict[str, Any] = {}
        latest_complete_m15 = {}
        for instrument, (bid_bar, ask_bar) in market.items():
            latest_complete_m15[instrument] = _utc_iso(bid_bar.time)
            payload = state["instruments"][instrument].get("position")
            if payload is None:
                instruments[instrument] = None
                continue
            position = ShadowPosition(**payload)
            is_buy = position.side == OrderSide.BUY.value
            bar_end = pd.Timestamp(bid_bar.time) + pd.Timedelta(minutes=15)
            if bar_end <= pd.Timestamp(position.opened_at):
                executable_close = position.entry_bid if is_buy else position.entry_ask
            else:
                executable_close = bid_bar.close if is_buy else ask_bar.close
            direction = 1.0 if is_buy else -1.0
            instruments[instrument] = {
                "side": position.side,
                "opened_at": position.opened_at,
                "entry_price": position.entry_price,
                "entry_atr": position.entry_atr,
                "executable_close": executable_close,
                "pnl_atr_gross": direction
                * (executable_close - position.entry_price)
                / position.entry_atr,
            }
        mark = {
            "observed_at": _utc_iso(now),
            "latest_complete_m15": latest_complete_m15,
            "closed_trade_count": len(state.get("closed_trades", [])),
            "instruments": instruments,
        }
        marks = state.setdefault("portfolio_marks", [])
        if marks:
            previous = marks[-1]
            unchanged = (
                previous.get("latest_complete_m15") == latest_complete_m15
                and previous.get("closed_trade_count") == mark["closed_trade_count"]
                and previous.get("instruments") == instruments
            )
            if unchanged:
                return
        marks.append(mark)

    @staticmethod
    def _instrument_state(state: dict[str, Any], instrument: str) -> dict[str, Any]:
        return state["instruments"].setdefault(
            instrument,
            {
                "last_evaluated_h3": None,
                "last_processed_m15": None,
                "position": None,
            },
        )

    def _aligned_m15(self, instrument: str) -> tuple[list[Candle], list[Candle]]:
        cached = self._market_cache.get(instrument)
        request_count = (
            self.settings.candle_count
            if cached is None
            else self.settings.incremental_candle_count
        )
        bid, ask = self.broker.get_bid_ask_candles(instrument, "M15", request_count)
        if cached is not None:
            cached_last = pd.Timestamp(cached[0][-1].time)
            incoming_first = min(pd.Timestamp(item.time) for item in bid)
            if incoming_first > cached_last:
                log_event(
                    LOGGER,
                    logging.WARNING,
                    "shadow.market_cache.full_refresh",
                    strategy_id=SHADOW_STRATEGY_ID,
                    instrument=instrument,
                    cached_last_time=_utc_iso(cached_last),
                    incoming_first_time=_utc_iso(incoming_first),
                    reason="incremental_window_has_no_overlap",
                )
                bid, ask = self.broker.get_bid_ask_candles(
                    instrument, "M15", self.settings.candle_count
                )
            else:
                bid = [*cached[0], *bid]
                ask = [*cached[1], *ask]
        bid_by_time = {item.time: item for item in bid if item.complete}
        ask_by_time = {item.time: item for item in ask if item.complete}
        common = sorted(
            set(bid_by_time).intersection(ask_by_time), key=lambda value: pd.Timestamp(value)
        )
        if len(common) < 1500:
            raise RuntimeError(f"insufficient aligned M15 history for {instrument}")
        common = common[-self.settings.candle_count :]
        aligned = (
            [bid_by_time[key] for key in common],
            [ask_by_time[key] for key in common],
        )
        self._market_cache[instrument] = aligned
        return aligned

    def _refresh_daily_financing_snapshot(self, state: dict[str, Any]) -> None:
        observed_date = datetime.now(timezone.utc).date().isoformat()
        snapshots = state["financing_snapshots"]
        if snapshots and snapshots[-1].get("observed_date_utc") == observed_date:
            return
        metadata = self.broker.get_account_instruments(self.settings.instruments)
        instruments = {}
        for item in metadata:
            financing = item.get("financing", {})
            instruments[str(item["name"])] = {
                "pip_location": int(item["pipLocation"]),
                "margin_rate": float(item["marginRate"]),
                "long_rate": float(financing["longRate"]),
                "short_rate": float(financing["shortRate"]),
                "financing_days_of_week": list(
                    financing.get("financingDaysOfWeek", [])
                ),
            }
        snapshot = {
            "observed_at": _utc_iso(datetime.now(timezone.utc)),
            "observed_date_utc": observed_date,
            "instruments": instruments,
        }
        snapshots.append(snapshot)
        log_event(
            LOGGER,
            logging.INFO,
            "shadow.financing.snapshot",
            strategy_id=SHADOW_STRATEGY_ID,
            observed_date_utc=observed_date,
            instruments=instruments,
        )

    def _close_position(
        self,
        state: dict[str, Any],
        instrument_state: dict[str, Any],
        position: ShadowPosition,
        exit_time: str,
        exit_price: float,
        exit_reason: str,
        pnl_atr: float,
        checkpoint_atr: float | None = None,
        rsi_mean: float | None = None,
        rsi_upper_bound: float | None = None,
    ) -> None:
        record = {
            **asdict(position),
            "closed_at": exit_time,
            "exit_price": exit_price,
            "exit_reason": exit_reason,
            "pnl_atr_gross": pnl_atr,
            "exit_checkpoint_atr": checkpoint_atr,
            "directional_rsi_mean": rsi_mean,
            "directional_rsi_upper_bound": rsi_upper_bound,
        }
        state["closed_trades"].append(record)
        instrument_state["position"] = None
        log_event(
            LOGGER,
            logging.INFO,
            "shadow.position.closed",
            strategy_id=SHADOW_STRATEGY_ID,
            instrument=position.instrument,
            side=position.side,
            opened_at=position.opened_at,
            closed_at=exit_time,
            exit_reason=exit_reason,
            entry_price=position.entry_price,
            exit_price=exit_price,
            pnl_atr_gross=pnl_atr,
            checkpoint_atr=checkpoint_atr,
            directional_rsi_mean=rsi_mean,
            directional_rsi_upper_bound=rsi_upper_bound,
        )

    def _process_position(
        self,
        state: dict[str, Any],
        instrument: str,
        instrument_state: dict[str, Any],
        bid: Sequence[Candle],
        ask: Sequence[Candle],
    ) -> None:
        position_payload = instrument_state.get("position")
        latest_time = _utc_iso(bid[-1].time)
        if position_payload is None:
            instrument_state["last_processed_m15"] = latest_time
            return
        position = ShadowPosition(**position_payload)
        last_processed = instrument_state.get("last_processed_m15")
        if last_processed is None:
            raise RuntimeError(f"open {instrument} shadow position lacks M15 cursor")
        timestamps = [pd.Timestamp(item.time) for item in bid]
        cursor = pd.Timestamp(last_processed)
        if cursor < timestamps[0]:
            raise RuntimeError(
                f"{instrument} shadow position exceeds retained M15 recovery window"
            )
        raw_rsi = rsi([item.close for item in bid], H3_RUNNER_RSI_PERIOD)
        for index, timestamp in enumerate(timestamps):
            if timestamp <= cursor:
                continue
            bid_bar, ask_bar = bid[index], ask[index]
            instrument_state["last_processed_m15"] = _utc_iso(timestamp)
            is_buy = position.side == OrderSide.BUY.value
            stop_hit = (
                bid_bar.low <= position.stop_loss
                if is_buy
                else ask_bar.high >= position.stop_loss
            )
            if stop_hit:
                self._close_position(
                    state,
                    instrument_state,
                    position,
                    _utc_iso(timestamp + pd.Timedelta(minutes=15)),
                    position.stop_loss,
                    "STOP",
                    -H3_RUNNER_STOP_ATR,
                )
                break

            executable_close = bid_bar.close if is_buy else ask_bar.close
            rsi_window = raw_rsi[index - H3_RUNNER_RSI_WINDOW + 1 : index + 1]
            decision = evaluate_completed_m15(
                position.runner_state(), executable_close, rsi_window
            )
            if decision.checkpoint_atr is not None:
                previous_checkpoint = position.highest_checkpoint
                position.highest_checkpoint = decision.state.highest_checkpoint
                instrument_state["position"] = asdict(position)
                checkpoint = {
                    "instrument": instrument,
                    "side": position.side,
                    "signal_time": position.signal_time,
                    "opened_at": position.opened_at,
                    "bar_time": _utc_iso(timestamp),
                    "progress_atr": decision.progress_atr,
                    "entry_price": position.entry_price,
                    "entry_atr": position.entry_atr,
                    "executable_close": executable_close,
                    "previous_highest_checkpoint": previous_checkpoint,
                    "raw_rsi_window": [float(value) for value in rsi_window],
                    "checkpoint_atr": decision.checkpoint_atr,
                    "directional_rsi_mean": decision.directional_rsi_mean,
                    "directional_rsi_upper_bound": decision.rsi_upper_bound,
                    "action": decision.action.value,
                }
                state["checkpoints"].append(checkpoint)
                log_event(
                    LOGGER,
                    logging.INFO,
                    "shadow.checkpoint.evaluated",
                    strategy_id=SHADOW_STRATEGY_ID,
                    **checkpoint,
                )
            if decision.action is H3ExitAction.EXIT_RSI:
                self._close_position(
                    state,
                    instrument_state,
                    position,
                    _utc_iso(timestamp + pd.Timedelta(minutes=15)),
                    executable_close,
                    "RSI_EXIT",
                    decision.progress_atr,
                    decision.checkpoint_atr,
                    decision.directional_rsi_mean,
                    decision.rsi_upper_bound,
                )
                break
        if instrument_state.get("position") is None:
            instrument_state["last_processed_m15"] = latest_time

    def _process_entry(
        self,
        state: dict[str, Any],
        instrument: str,
        instrument_state: dict[str, Any],
        bid: Sequence[Candle],
    ) -> None:
        h3 = aggregate_completed_m15_to_utc_h3(bid)
        if len(h3) < 100:
            raise RuntimeError(f"insufficient complete UTC H3 history for {instrument}")
        latest_h3_time = _utc_iso(h3[-1].time)
        if instrument_state.get("last_evaluated_h3") == latest_h3_time:
            return
        instrument_state["last_evaluated_h3"] = latest_h3_time
        signal = latest_frozen_h3_signal(h3)
        if signal is None:
            return

        signal_id = f"{instrument}-{signal.signal_time}-{signal.side.value}"
        if instrument_state.get("position") is not None:
            skipped = {
                "signal_id": signal_id,
                "instrument": instrument,
                "signal_time": signal.signal_time,
                "decision_time": signal.decision_time,
                "side": signal.side.value,
                "signal_open": signal.signal_open,
                "signal_close": signal.signal_close,
                "signal_band": signal.signal_band,
                "entry_atr": signal.entry_atr,
                "reason": "POSITION_ALREADY_OPEN",
            }
            state["skipped_signals"].append(skipped)
            log_event(
                LOGGER,
                logging.INFO,
                "shadow.signal.skipped",
                strategy_id=SHADOW_STRATEGY_ID,
                **skipped,
            )
            return

        quote = self.broker.get_quote(instrument)
        lateness = (
            pd.Timestamp(quote.time) - pd.Timestamp(signal.decision_time)
        ).total_seconds()
        if lateness < -60.0 or lateness > self.settings.maximum_signal_lateness_seconds:
            skipped = {
                "signal_id": signal_id,
                "instrument": instrument,
                "signal_time": signal.signal_time,
                "decision_time": signal.decision_time,
                "side": signal.side.value,
                "signal_open": signal.signal_open,
                "signal_close": signal.signal_close,
                "signal_band": signal.signal_band,
                "entry_atr": signal.entry_atr,
                "quote_time": quote.time,
                "lateness_seconds": lateness,
                "reason": "STALE_OR_EARLY_SIGNAL",
            }
            state["skipped_signals"].append(skipped)
            log_event(
                LOGGER,
                logging.WARNING,
                "shadow.signal.skipped",
                strategy_id=SHADOW_STRATEGY_ID,
                **skipped,
            )
            return

        entry_price = quote.ask if signal.side is OrderSide.BUY else quote.bid
        direction = 1.0 if signal.side is OrderSide.BUY else -1.0
        position = ShadowPosition(
            instrument=instrument,
            side=signal.side.value,
            signal_time=signal.signal_time,
            decision_time=signal.decision_time,
            opened_at=_utc_iso(quote.time),
            signal_open=signal.signal_open,
            signal_close=signal.signal_close,
            signal_band=signal.signal_band,
            entry_bid=quote.bid,
            entry_ask=quote.ask,
            entry_price=entry_price,
            entry_atr=signal.entry_atr,
            stop_loss=entry_price - direction * H3_RUNNER_STOP_ATR * signal.entry_atr,
        )
        instrument_state["position"] = asdict(position)
        instrument_state["last_processed_m15"] = _utc_iso(bid[-1].time)
        log_event(
            LOGGER,
            logging.INFO,
            "shadow.position.opened",
            strategy_id=SHADOW_STRATEGY_ID,
            signal_id=signal_id,
            instrument=instrument,
            side=position.side,
            signal_time=position.signal_time,
            decision_time=position.decision_time,
            opened_at=position.opened_at,
            entry_price=position.entry_price,
            entry_bid=position.entry_bid,
            entry_ask=position.entry_ask,
            entry_spread=position.entry_ask - position.entry_bid,
            signal_open=position.signal_open,
            signal_close=position.signal_close,
            signal_band=position.signal_band,
            entry_atr=position.entry_atr,
            stop_loss=position.stop_loss,
            take_profit=None,
            maximum_holding_time=None,
            order_submission_available=False,
        )

    def run_once(self) -> Mapping[str, Any]:
        cycle_id = uuid.uuid4().hex
        context = set_log_context(
            cycle_id=cycle_id,
            broker="oanda",
            strategy_id=SHADOW_STRATEGY_ID,
        )
        started = time.perf_counter()
        try:
            state = self.store.load()
            try:
                self._refresh_daily_financing_snapshot(state)
            except Exception as exc:
                # Missing cost metadata must be visible but cannot change signals.
                log_event(
                    LOGGER,
                    logging.ERROR,
                    "shadow.financing.snapshot_failed",
                    strategy_id=SHADOW_STRATEGY_ID,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
            instrument_results = {}
            market = {}
            for instrument in self.settings.instruments:
                instrument_state = self._instrument_state(state, instrument)
                bid, ask = self._aligned_m15(instrument)
                market[instrument] = (bid[-1], ask[-1])
                self._process_position(state, instrument, instrument_state, bid, ask)
                self._process_entry(state, instrument, instrument_state, bid)
                instrument_results[instrument] = {
                    "latest_complete_m15": _utc_iso(bid[-1].time),
                    "last_evaluated_h3": instrument_state.get("last_evaluated_h3"),
                    "position_open": instrument_state.get("position") is not None,
                }
            self._record_portfolio_mark(state, market)
            self._record_successful_cycle(state, instrument_results)
            self.store.save(state)
            result = {
                "status": "SHADOW_CYCLE_COMPLETE",
                "cycle_id": cycle_id,
                "order_submission_available": False,
                "closed_trades": len(state["closed_trades"]),
                "skipped_signals": len(state["skipped_signals"]),
                "checkpoints": len(state["checkpoints"]),
                "financing_snapshots": len(state["financing_snapshots"]),
                "instruments": instrument_results,
            }
            log_event(
                LOGGER,
                logging.INFO,
                "shadow.cycle.completed",
                duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
                **result,
            )
            return result
        except Exception as exc:
            self._record_failed_cycle(cycle_id, exc)
            raise
        finally:
            reset_log_context(context)

    def run_forever(self) -> None:
        while True:
            try:
                self.run_once()
            except Exception as exc:
                log_event(
                    LOGGER,
                    logging.ERROR,
                    "shadow.cycle.failed",
                    exc_info=True,
                    strategy_id=SHADOW_STRATEGY_ID,
                    error_type=type(exc).__name__,
                    error=str(exc),
                    order_submission_available=False,
                )
            time.sleep(self.settings.poll_seconds)


def _required_environment(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required")
    return value


def build_from_environment() -> OandaH3ShadowTrader:
    broker = OandaBroker(
        OandaConfig(
            account_id=_required_environment("OANDA_ACCOUNT_ID"),
            api_token=_required_environment("OANDA_API_TOKEN"),
            environment=os.getenv("OANDA_ENVIRONMENT", "practice").strip().lower(),
            allow_order_submission=False,
            timeout_seconds=float(os.getenv("QB_OANDA_TIMEOUT_SECONDS", "15")),
        )
    )
    settings = OandaH3ShadowSettings(
        candle_count=int(os.getenv("QB_H3_SHADOW_CANDLE_COUNT", "5000")),
        incremental_candle_count=int(
            os.getenv("QB_H3_SHADOW_INCREMENTAL_CANDLE_COUNT", "64")
        ),
        poll_seconds=float(os.getenv("QB_H3_SHADOW_POLL_SECONDS", "300")),
        maximum_signal_lateness_seconds=float(
            os.getenv("QB_H3_SHADOW_MAX_SIGNAL_LATENESS_SECONDS", "600")
        ),
        maximum_coverage_gap_seconds=float(
            os.getenv(
                "QB_H3_SHADOW_MAX_COVERAGE_GAP_SECONDS",
                str(DEFAULT_MAXIMUM_COVERAGE_GAP_SECONDS),
            )
        ),
        state_path=Path(
            os.getenv("QB_H3_SHADOW_STATE_PATH", "logs/oanda_h3_shadow_state.json")
        ).expanduser(),
    )
    return OandaH3ShadowTrader(broker, settings)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--log-level")
    parser.add_argument("--log-dir")
    parser.add_argument("--no-console", action="store_true")
    args = parser.parse_args()
    log_settings = logging_settings_from_environment()
    if args.log_level:
        log_settings["level"] = args.log_level
    if args.log_dir:
        log_settings["log_dir"] = args.log_dir
    if args.no_console:
        log_settings["console"] = False
    log_path = configure_logging(**log_settings)
    log_event(
        LOGGER,
        logging.INFO,
        "shadow.system.starting",
        strategy_id=SHADOW_STRATEGY_ID,
        run_mode="once" if args.once else "continuous",
        log_path=str(log_path),
        order_submission_available=False,
    )
    try:
        trader = build_from_environment()
        if args.once:
            result = trader.run_once()
            print(json.dumps(result, indent=2))
        else:
            trader.run_forever()
    except (TypeError, ValueError) as exc:
        log_event(
            LOGGER,
            logging.ERROR,
            "shadow.system.configuration_error",
            error_type=type(exc).__name__,
            error=str(exc),
            order_submission_available=False,
        )
        return 2
    except Exception as exc:
        log_event(
            LOGGER,
            logging.ERROR,
            "shadow.system.failed",
            exc_info=True,
            error_type=type(exc).__name__,
            error=str(exc),
            order_submission_available=False,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
