"""Learn ATR-rung-specific RSI gates and test them on the uncapped H3 runner."""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_rsi_exit import (
    RSI_PERIOD,
    RSI_WINDOW,
    _metrics,
    _period_metrics,
    reject_rsi_strength,
)
from research.oanda_profile5.h3_rsi_profit_crossing import _directional_window
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_dynamic_gate.json")
CHECKPOINT_STEP_ATR = 0.50
HIGH_RUNG_BUCKET = 7  # +3.5 ATR and above share a reference.
PRIOR_SUCCESS_EVENTS = 50
ALPHA = 0.05


def rung_bucket(checkpoint_number: int) -> int:
    if checkpoint_number < 1:
        raise ValueError("checkpoint_number must be positive")
    return min(checkpoint_number, HIGH_RUNG_BUCKET)


def _rung_label(bucket: int) -> str:
    level = bucket * CHECKPOINT_STEP_ATR
    return f">={level:.2f}_atr" if bucket == HIGH_RUNG_BUCKET else f"+{level:.2f}_atr"


def shrink_reference(
    local_mean: float,
    local_count: int,
    global_mean: float,
    prior_count: int = PRIOR_SUCCESS_EVENTS,
) -> float:
    return (local_count * local_mean + prior_count * global_mean) / (local_count + prior_count)


def _trade_progress_path(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
) -> tuple[list[float], bool]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    stop_prices = (
        bid["low"].to_numpy(copy=False)[start:]
        if is_buy
        else ask["high"].to_numpy(copy=False)[start:]
    )
    stop_mask = (
        stop_prices <= trade.stop_loss
        if is_buy
        else stop_prices >= trade.stop_loss
    )
    stop_offsets = np.flatnonzero(stop_mask)
    resolved_bars = int(stop_offsets[0]) if len(stop_offsets) else len(stop_prices)
    close_prices = (
        bid["close"].to_numpy(copy=False)[start : start + resolved_bars]
        if is_buy
        else ask["close"].to_numpy(copy=False)[start : start + resolved_bars]
    )
    progresses = direction * (close_prices - trade.entry_price) / trade.barrier_atr_h3
    return progresses.tolist(), bool(len(stop_offsets))


def _collect_events(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        start = positions[trade.decision_time]
        progresses, stopped = _trade_progress_path(trade, start, bid, ask)
        if not progresses:
            continue
        future_max = np.maximum.accumulate(np.asarray(progresses)[::-1])[::-1]
        next_checkpoint = 1
        for offset, progress in enumerate(progresses):
            reached = math.floor((progress + 1e-12) / CHECKPOINT_STEP_ATR)
            if reached < next_checkpoint:
                continue
            next_checkpoint = reached + 1
            end = start + offset + 1
            values = rsi_values.iloc[end - RSI_WINDOW : end]
            if len(values) != RSI_WINDOW or values.isna().any():
                continue
            next_level = (reached + 1) * CHECKPOINT_STEP_ATR
            later_max = float(future_max[offset + 1]) if offset + 1 < len(progresses) else -math.inf
            continued = later_max >= next_level
            if not continued and not stopped:
                # The historical series ended before either the next rung or
                # the protective stop resolved this continuation outcome.
                continue
            directional_values = _directional_window(values, trade.side)
            rows.append(
                {
                    "year": int(trade.year),
                    "side": trade.side,
                    "checkpoint_number": reached,
                    "rung_bucket": rung_bucket(reached),
                    "checkpoint_atr": reached * CHECKPOINT_STEP_ATR,
                    "average_directional_rsi": float(directional_values.mean()),
                    "continued_to_next_rung": int(continued),
                }
            )
    return pd.DataFrame(rows)


def _learn_references(events: pd.DataFrame) -> tuple[dict[int, float], dict[str, Any]]:
    successful = events[events.continued_to_next_rung == 1]
    global_mean = float(successful.average_directional_rsi.mean())
    references: dict[int, float] = {}
    diagnostics: dict[str, Any] = {}
    for bucket in range(1, HIGH_RUNG_BUCKET + 1):
        group = events[events.rung_bucket == bucket]
        success = group[group.continued_to_next_rung == 1]
        failure = group[group.continued_to_next_rung == 0]
        local_mean = (
            float(success.average_directional_rsi.mean()) if len(success) else global_mean
        )
        reference = shrink_reference(local_mean, len(success), global_mean)
        references[bucket] = reference
        auc = None
        if len(success) and len(failure):
            auc = float(
                mannwhitneyu(
                    success.average_directional_rsi,
                    failure.average_directional_rsi,
                    alternative="greater",
                ).statistic
                / (len(success) * len(failure))
            )
        diagnostics[_rung_label(bucket)] = {
            "events": len(group),
            "successful_continuations": len(success),
            "continuation_rate": float(group.continued_to_next_rung.mean()) if len(group) else None,
            "successful_mean_rsi": local_mean,
            "failed_mean_rsi": (
                float(failure.average_directional_rsi.mean()) if len(failure) else None
            ),
            "auc_higher_rsi_predicts_continuation": auc,
            "shrunken_h0_reference": reference,
        }
    return references, {"global_successful_mean_rsi": global_mean, "rungs": diagnostics}


def _simulate_trade(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    references: dict[int, float] | None,
) -> dict[str, Any]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    next_checkpoint = 1
    last_close = float(trade.entry_price)
    available_bars = len(bid) - start
    bid_low = bid["low"].to_numpy(copy=False)
    bid_close = bid["close"].to_numpy(copy=False)
    ask_high = ask["high"].to_numpy(copy=False)
    ask_close = ask["close"].to_numpy(copy=False)
    rsi_array = rsi_values.to_numpy(copy=False)

    if references is None:
        stop_prices = bid_low[start:] if is_buy else ask_high[start:]
        stop_mask = (
            stop_prices <= trade.stop_loss
            if is_buy
            else stop_prices >= trade.stop_loss
        )
        stop_offsets = np.flatnonzero(stop_mask)
        if len(stop_offsets):
            return {
                "pnl_atr": -1.5,
                "exit_type": "STOP",
                "exit_m15_bar": int(stop_offsets[0]) + 1,
                "decision_checkpoint_atr": None,
                "gate_reference": None,
            }
        final_close = float(bid_close[-1] if is_buy else ask_close[-1])
        return {
            "pnl_atr": direction * (final_close - trade.entry_price) / trade.barrier_atr_h3,
            "exit_type": "CENSORED",
            "exit_m15_bar": available_bars,
            "decision_checkpoint_atr": None,
            "gate_reference": None,
        }

    for offset in range(available_bars):
        index = start + offset
        if is_buy:
            stop_hit = bid_low[index] <= trade.stop_loss
            executable_close = float(bid_close[index])
        else:
            stop_hit = ask_high[index] >= trade.stop_loss
            executable_close = float(ask_close[index])
        if stop_hit:
            return {
                "pnl_atr": -1.5,
                "exit_type": "STOP",
                "exit_m15_bar": offset + 1,
                "decision_checkpoint_atr": None,
                "gate_reference": None,
            }
        last_close = executable_close
        progress = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
        reached = math.floor((progress + 1e-12) / CHECKPOINT_STEP_ATR)
        if reached >= next_checkpoint:
            next_checkpoint = reached + 1
            if references is not None:
                end = start + offset + 1
                values = rsi_array[end - RSI_WINDOW : end]
                if len(values) == RSI_WINDOW and np.isfinite(values).all():
                    reference = references[rung_bucket(reached)]
                    directional_values = values if is_buy else 100.0 - values
                    rejected, _, _ = reject_rsi_strength(
                        directional_values,
                        reference,
                        ALPHA,
                        "student_t",
                    )
                    if rejected:
                        return {
                            "pnl_atr": progress,
                            "exit_type": "RSI_EXIT",
                            "exit_m15_bar": offset + 1,
                            "decision_checkpoint_atr": reached * CHECKPOINT_STEP_ATR,
                            "gate_reference": reference,
                        }
    return {
        "pnl_atr": direction * (last_close - trade.entry_price) / trade.barrier_atr_h3,
        "exit_type": "CENSORED",
        "exit_m15_bar": available_bars,
        "decision_checkpoint_atr": None,
        "gate_reference": None,
    }


def _run(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
    references: dict[int, float] | None,
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(
            trade, positions[trade.decision_time], bid, ask, rsi_values, references
        )
        rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
    return pd.DataFrame(rows)


def _event_diagnostics(events: pd.DataFrame) -> dict[str, Any]:
    _, diagnostics = _learn_references(events)
    return diagnostics


def _exit_counts(results: pd.DataFrame) -> dict[str, int]:
    exits = results[results.exit_type == "RSI_EXIT"]
    return {
        f"+{float(level):.2f}_atr": int(count)
        for level, count in exits.decision_checkpoint_atr.value_counts().sort_index().items()
    }


def _resolved_period_metrics(results: pd.DataFrame) -> dict[str, Any]:
    resolved = results[results.exit_type != "CENSORED"]
    metrics = _period_metrics(resolved)
    metrics["censored_trades"] = int((results.exit_type == "CENSORED").sum())
    return metrics


def analyze(source: Path, dataset: Path, report_path: Path) -> dict[str, Any]:
    candidates = pd.read_csv(dataset)
    candidates["decision_time"] = pd.to_datetime(candidates.decision_time, utc=True)
    candidates["year"] = pd.to_datetime(candidates.signal_time, utc=True).dt.year
    bid = _frame(source / "raw" / "m15_bid.csv.gz")
    ask = _frame(source / "raw" / "m15_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    rsi_values = pd.Series(rsi(bid.close.to_list(), RSI_PERIOD), index=bid.index, dtype=float)
    positions = {timestamp: index for index, timestamp in enumerate(common)}

    events = _collect_events(candidates, bid, ask, rsi_values, positions)
    development_events = events[events.year <= 2020]
    recent_events = events[events.year >= 2021]
    references, development_diagnostics = _learn_references(development_events)

    uncapped_baseline = _run(candidates, bid, ask, rsi_values, positions, None)
    dynamic_results = _run(candidates, bid, ask, rsi_values, positions, references)
    constant_results = _run(
        candidates,
        bid,
        ask,
        rsi_values,
        positions,
        {bucket: 60.0 for bucket in range(1, HIGH_RUNG_BUCKET + 1)},
    )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "experiment": {
            "take_profit": None,
            "stop_loss_atr": -1.5,
            "checkpoint_step_atr": CHECKPOINT_STEP_ATR,
            "holding_horizon": "none; positions continue until RSI exit, stop, or historical data end",
            "continuation_label": "subsequently reaches the next +0.5 ATR close rung before stop; data-end outcomes are censored",
            "reference_learning": "2015-2020 successful-continuation mean, shrunk by 50 events toward global successful mean",
            "high_rung_pool": ">=+3.5 ATR",
            "alpha": ALPHA,
            "critical_distribution": "Student t with 29 degrees of freedom",
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "development_gate_diagnostics": development_diagnostics,
        "recent_gate_diagnostics_not_used_for_fitting": _event_diagnostics(recent_events),
        "learned_references": {
            _rung_label(bucket): value for bucket, value in references.items()
        },
        "uncapped_without_exit": _resolved_period_metrics(uncapped_baseline),
        "constant_60_gate": {
            "metrics": _resolved_period_metrics(constant_results),
            "exit_counts": _exit_counts(constant_results),
        },
        "dynamic_gate": {
            "metrics": _resolved_period_metrics(dynamic_results),
            "exit_counts": _exit_counts(dynamic_results),
        },
        "limitations": [
            "Gate references are estimated from development events and the development backtest is in-sample.",
            "Continuation to the next rung is a diagnostic target, not the complete economic value of holding.",
            "Repeated nominal 5% tests remain an empirical trailing rule rather than family-wise inference.",
            "The recent period has already been inspected in prior H3 studies.",
            "Financing, slippage, latency, and portfolio concurrency are not included.",
            "Historical-data-end positions are censored and excluded from performance metrics.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Learned references:", report["learned_references"])
    for name, results in (("constant_60", constant_results), ("dynamic", dynamic_results)):
        period_metrics = _resolved_period_metrics(results)
        development = period_metrics["development_2015_2020"]
        recent = period_metrics["recent_2021_2026"]
        print(
            f"{name}: development PF={development['profit_factor']:.3f} "
            f"net={development['net_atr_units']:.1f}; recent PF={recent['profit_factor']:.3f} "
            f"net={recent['net_atr_units']:.1f} DD={recent['max_drawdown_atr_units']:.1f}"
        )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    analyze(Path(args.source), Path(args.dataset), Path(args.report))


if __name__ == "__main__":
    main()
