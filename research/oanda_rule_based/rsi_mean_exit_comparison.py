"""Test the P5 RSI-mean exit on a frozen cohort of P1/P2 entries.

The original initial stop is retained, the original dynamic rule family and
profit target are removed, and an uncapped runner exits when the P5 latest-30
M15 directional RSI test rejects strength at a newly crossed +0.5 H4-ATR
checkpoint.  Frozen baseline entry cohorts isolate exit quality from the
feedback that holding time otherwise has on later entry availability.

Run: python -m research.oanda_rule_based.rsi_mean_exit_comparison
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, rsi
from research.oanda_profile5.h3_rsi_exit import reject_rsi_strength
from research.oanda_profile5.timeframe_sweep import _frame
from research.oanda_rule_based.backtest import _h4_indices, _latest_closed
from research.oanda_rule_based.exit_overlay_harness import DATASETS


ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "artifacts" / "oanda_rule_based_oos" / "reports" / "exit_overlay_study"
OUT = ROOT / "artifacts" / "oanda_rule_based_rsi_mean_exit"
UNITS = 1_000.0
PIP_SIZE = 0.0001
SLIPPAGE_PIPS_PER_SIDE = 0.1
RSI_WINDOW = 30
RSI_NULL = 60.0
ALPHA = 0.05
CHECKPOINT_ATR = 0.5


@dataclass
class Active:
    cohort_id: int
    profile: int
    side: OrderSide
    entry_time: pd.Timestamp
    entry_price: float
    stop_loss: float
    initial_risk_usd: float
    entry_h4_atr: float
    baseline_r: float
    next_checkpoint: int = 1
    last_m15_index: int = -1


def _metrics(frame: pd.DataFrame, column: str) -> dict[str, Any]:
    if frame.empty:
        return {"trades": 0}
    values = frame[column].astype(float)
    gains = float(values[values > 0].sum())
    losses = float(-values[values < 0].sum())
    equity = values.cumsum()
    drawdown = equity - equity.cummax()
    sd = float(values.std(ddof=1)) if len(values) > 1 else 0.0
    return {
        "trades": int(len(values)),
        "win_rate": float((values > 0).mean()),
        "profit_factor": gains / losses if losses else 99.9,
        "net_r": float(values.sum()),
        "mean_r": float(values.mean()),
        "median_r": float(values.median()),
        "maximum_drawdown_r": float(-drawdown.min()),
        "naive_t_stat": float(values.mean() / sd * math.sqrt(len(values))) if sd else 0.0,
    }


def _cohort(dataset: str) -> pd.DataFrame:
    path = BASELINE / f"baseline_{dataset}.csv.gz"
    frame = pd.read_csv(path)
    frame["entry_time"] = pd.to_datetime(frame.entry_time, utc=True)
    frame = frame.sort_values("entry_time").reset_index(drop=True)
    frame["cohort_id"] = range(len(frame))
    return frame


def simulate(dataset: str) -> pd.DataFrame:
    cfg = DATASETS[dataset]
    cohort = _cohort(dataset)
    bid = _frame(cfg["m5"] / "m5_bid.csv.gz")
    ask = _frame(cfg["m5"] / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(cfg["m15"])
    h4 = _frame(cfg["h4"])
    start, end = pd.Timestamp(cfg["start"], tz="UTC"), pd.Timestamp(cfg["end"], tz="UTC")
    warmup = start - pd.Timedelta(days=400)
    bid, ask = bid[(bid.index >= warmup) & (bid.index < end)], ask[(ask.index >= warmup) & (ask.index < end)]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15, h4 = m15[(m15.index >= warmup) & (m15.index < end)], h4[(h4.index >= warmup) & (h4.index < end)]
    rsi_values = np.array([np.nan if x is None else float(x) for x in rsi(m15.close.astype(float).tolist(), 14)])
    h4_atr = np.array([
        np.nan if x is None else float(x)
        for x in atr(h4.high.astype(float).tolist(), h4.low.astype(float).tolist(), h4.close.astype(float).tolist(), 14)
    ])
    by_time = {timestamp: group for timestamp, group in cohort.groupby("entry_time", sort=False)}
    active: list[Active] = []
    results: list[dict[str, Any]] = []
    slip = SLIPPAGE_PIPS_PER_SIDE * PIP_SIZE
    first = int(common.searchsorted(start, side="left"))

    def activate(row: Any, timestamp: pd.Timestamp, entry_atr: float) -> Active:
        side = OrderSide.BUY if row.side == "BUY" else OrderSide.SELL
        risk_price = float(row.initial_risk_usd) / UNITS
        stop = float(row.entry_price) - risk_price if side is OrderSide.BUY else float(row.entry_price) + risk_price
        return Active(
            int(row.cohort_id), int(row.profile), side, timestamp,
            float(row.entry_price), stop, float(row.initial_risk_usd),
            entry_atr, float(row.net_r),
        )

    def close(position: Active, timestamp: pd.Timestamp, price: float, reason: str, checkpoint: float | None = None) -> None:
        direction = 1.0 if position.side is OrderSide.BUY else -1.0
        net_usd = direction * (price - position.entry_price) * UNITS
        results.append({
            "dataset": dataset,
            "cohort_id": position.cohort_id,
            "profile": position.profile,
            "side": position.side.value,
            "entry_time": position.entry_time,
            "exit_time": timestamp,
            "entry_price": position.entry_price,
            "exit_price": price,
            "entry_h4_atr": position.entry_h4_atr,
            "initial_risk_usd": position.initial_risk_usd,
            "baseline_rule_r": position.baseline_r,
            "rsi_mean_r": net_usd / position.initial_risk_usd,
            "exit_reason": reason,
            "exit_checkpoint_atr": checkpoint,
            "holding_hours": (timestamp - position.entry_time).total_seconds() / 3600.0,
        })

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        if timestamp >= end:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        if m15_index < RSI_WINDOW - 1 or h4_index < 14 or not math.isfinite(h4_atr[h4_index]):
            continue
        new_rows = by_time.get(timestamp)
        # P2 limit fills occur during the M5 bar in the baseline harness and
        # are exposed to that bar's protective range. P1 market fills occur at
        # its close, so they join after this bar is processed.
        if new_rows is not None:
            active.extend(activate(row, timestamp, h4_atr[h4_index]) for row in new_rows.itertuples(index=False) if row.profile == 2)

        bid_bar, ask_bar = bid.iloc[base_index], ask.iloc[base_index]
        survivors: list[Active] = []
        for position in active:
            is_buy = position.side is OrderSide.BUY
            stop_hit = float(bid_bar.low) <= position.stop_loss if is_buy else float(ask_bar.high) >= position.stop_loss
            if stop_hit:
                price = min(float(bid_bar.open), position.stop_loss) - slip if is_buy else max(float(ask_bar.open), position.stop_loss) + slip
                close(position, timestamp, price, "initial_stop")
                continue

            if m15_index != position.last_m15_index:
                position.last_m15_index = m15_index
                executable = float(bid_bar.close if is_buy else ask_bar.close)
                direction = 1.0 if is_buy else -1.0
                progress_atr = direction * (executable - position.entry_price) / position.entry_h4_atr
                reached = math.floor((progress_atr + 1e-12) / CHECKPOINT_ATR)
                if reached >= position.next_checkpoint:
                    position.next_checkpoint = reached + 1
                    window = rsi_values[m15_index - RSI_WINDOW + 1 : m15_index + 1]
                    directional = window if is_buy else 100.0 - window
                    rejected, _, _ = reject_rsi_strength(directional, RSI_NULL, ALPHA, "student_t")
                    if rejected:
                        price = executable - slip if is_buy else executable + slip
                        close(position, timestamp, price, "rsi_mean_exit", reached * CHECKPOINT_ATR)
                        continue
            survivors.append(position)
        active = survivors

        if new_rows is not None:
            active.extend(activate(row, timestamp, h4_atr[h4_index]) for row in new_rows.itertuples(index=False) if row.profile == 1)

    final_index = min(len(common) - 1, int(common.searchsorted(end, side="left") - 1))
    timestamp = common[final_index]
    for position in active:
        raw = float(bid.iloc[final_index].close if position.side is OrderSide.BUY else ask.iloc[final_index].close)
        price = raw - slip if position.side is OrderSide.BUY else raw + slip
        close(position, timestamp, price, "end_of_test")
    result = pd.DataFrame(results).sort_values("cohort_id").reset_index(drop=True)
    if len(result) != len(cohort):
        missing = sorted(set(cohort.cohort_id) - set(result.cohort_id))
        raise RuntimeError(f"{dataset}: expected {len(cohort)} results, got {len(result)}; missing={missing}")
    return result


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    report_only = sys.argv[1:] == ["--report-only"]
    requested = [] if report_only else (sys.argv[1:] or list(DATASETS))
    unknown = set(requested) - set(DATASETS)
    if unknown:
        raise SystemExit(f"unknown dataset(s): {', '.join(sorted(unknown))}")
    for dataset in requested:
        print(f"replaying frozen P1/P2 cohort: {dataset}", flush=True)
        frame = simulate(dataset)
        frame.to_csv(OUT / f"trades_{dataset}.csv.gz", index=False, compression="gzip")

    frames, datasets = [], {}
    for dataset in DATASETS:
        path = OUT / f"trades_{dataset}.csv.gz"
        if not path.exists():
            raise RuntimeError(f"missing {path}; run the complete experiment first")
        frame = pd.read_csv(path)
        frames.append(frame)
        datasets[dataset] = {
            "original_rule_exit": _metrics(frame, "baseline_rule_r"),
            "rsi_mean_exit": _metrics(frame, "rsi_mean_r"),
            "rsi_exit_reasons": frame.exit_reason.value_counts().to_dict(),
        }
    combined = pd.concat(frames, ignore_index=True).sort_values(["dataset", "cohort_id"])
    combined.to_csv(OUT / "trades_all.csv.gz", index=False, compression="gzip")
    combined["paired_delta_r"] = combined.rsi_mean_r - combined.baseline_rule_r
    blocking_sensitivity = {}
    for dataset, group in combined.groupby("dataset", sort=False):
        free_at: pd.Timestamp | None = None
        accepted = []
        for row in group.sort_values("entry_time").itertuples(index=False):
            entry_time, exit_time = pd.Timestamp(row.entry_time), pd.Timestamp(row.exit_time)
            if free_at is None or entry_time >= free_at:
                accepted.append(row)
                free_at = exit_time
        accepted_frame = pd.DataFrame(accepted)
        blocking_sensitivity[dataset] = {
            "known_entries": int(len(group)),
            "accepted_entries": int(len(accepted_frame)),
            "blocked_known_entries": int(len(group) - len(accepted_frame)),
            "accepted_rsi_net_r": float(accepted_frame.rsi_mean_r.sum()),
        }
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "question": "Do P1/P2 improve when their rule exit is replaced by P5's RSI-mean exit?",
        "design": {
            "entry_cohort": "Exact entries produced by the original P1/P2 system",
            "replacement": "Initial stop, uncapped profit, latest 30 M15 directional RSI at new +0.5 entry-H4-ATR checkpoints",
            "null": "directional RSI mean >= 60",
            "test": "one-sided Student t, alpha 0.05",
            "execution": "OANDA M5 bid/ask, 0.1 pip slippage per side",
            "portfolio_feedback": "disabled: every frozen entry is evaluated independently",
        },
        "combined": {
            "original_rule_exit": _metrics(combined, "baseline_rule_r"),
            "rsi_mean_exit": _metrics(combined, "rsi_mean_r"),
            "paired_mean_delta_r": float(combined.paired_delta_r.mean()),
            "paired_median_delta_r": float(combined.paired_delta_r.median()),
            "rsi_better_fraction": float((combined.paired_delta_r > 0).mean()),
            "by_profile": {
                str(profile): {
                    "original_rule_exit": _metrics(group, "baseline_rule_r"),
                    "rsi_mean_exit": _metrics(group, "rsi_mean_r"),
                }
                for profile, group in combined.groupby("profile")
            },
            "known_entry_blocking_sensitivity": blocking_sensitivity,
        },
        "datasets": datasets,
        "limitations": [
            "This isolates exit quality on a frozen entry cohort; it does not allow longer RSI-held positions to suppress later live entries.",
            "H4 ATR is the strategy-timeframe analogue of P5's H3 ATR checkpoint scale.",
            "Completed-bar OANDA replay is not MetaTrader tick/event parity.",
        ],
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
