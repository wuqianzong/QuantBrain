"""Compare causal timing triggers for the one-time H3 statistical RSI exit."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_pipeline import HORIZON_M15_BARS
from research.oanda_profile5.h3_rsi_exit import (
    RSI_PERIOD,
    RSI_WINDOW,
    _period_metrics,
    _period_outcome_effect,
    reject_rsi_strength,
)
from research.oanda_profile5.h3_rsi_path_analysis import directional_rsi
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_timing_sweep.json")
REFERENCE_LEVEL = 60.0
ALPHA = 0.05
SCHEDULES = (
    {"name": "fixed_30", "kind": "fixed_bar", "value": 30.0},
    {"name": "fixed_60", "kind": "fixed_bar", "value": 60.0},
    {"name": "fixed_96", "kind": "fixed_bar", "value": 96.0},
    {"name": "fixed_192", "kind": "fixed_bar", "value": 192.0},
    {"name": "adverse_close_0_50_atr", "kind": "adverse_close", "value": 0.50},
    {"name": "adverse_close_0_75_atr", "kind": "adverse_close", "value": 0.75},
    {"name": "adverse_close_1_00_atr", "kind": "adverse_close", "value": 1.00},
    {"name": "adverse_close_1_25_atr", "kind": "adverse_close", "value": 1.25},
    {"name": "giveback_1_00_to_0_50_atr", "kind": "giveback", "value": 0.50},
    {"name": "giveback_1_00_to_0_00_atr", "kind": "giveback", "value": 0.00},
)


def timing_triggered(
    schedule: dict[str, Any],
    elapsed_bars: int,
    progress_atr: float,
    peak_favorable_atr: float,
) -> bool:
    """Return whether an untested schedule should be evaluated at this close."""
    kind = schedule["kind"]
    value = float(schedule["value"])
    if kind == "fixed_bar":
        return elapsed_bars == int(value)
    if kind == "adverse_close":
        return progress_atr <= -value
    if kind == "giveback":
        return peak_favorable_atr >= 1.0 and progress_atr <= value
    raise ValueError(f"Unsupported timing kind: {kind}")


def _simulate_trade(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    schedule: dict[str, Any] | None,
) -> dict[str, Any]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    directional_values: list[float] = []
    peak_favorable = 0.0
    checked = False
    last_close = float(trade.entry_price)

    for offset in range(HORIZON_M15_BARS):
        bid_bar, ask_bar = bid.iloc[start + offset], ask.iloc[start + offset]
        if is_buy:
            stop_hit = bid_bar.low <= trade.stop_loss
            target_hit = bid_bar.high >= trade.take_profit
            executable_close = float(bid_bar.close)
            favorable = (float(bid_bar.high) - trade.entry_price) / trade.barrier_atr_h3
        else:
            stop_hit = ask_bar.high >= trade.stop_loss
            target_hit = ask_bar.low <= trade.take_profit
            executable_close = float(ask_bar.close)
            favorable = (trade.entry_price - float(ask_bar.low)) / trade.barrier_atr_h3
        if stop_hit or target_hit:
            return {
                "pnl_atr": -1.5 if stop_hit else 2.0,
                "exit_type": "STOP" if stop_hit else "TARGET",
                "exit_m15_bar": offset + 1,
                "trigger_progress_atr": None,
                "rsi_mean": None,
                "rsi_upper_bound": None,
            }

        last_close = executable_close
        peak_favorable = max(peak_favorable, favorable)
        raw_rsi = rsi_values.iloc[start + offset]
        if pd.notna(raw_rsi):
            directional_values.append(directional_rsi(float(raw_rsi), trade.side))
        progress = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
        elapsed = offset + 1
        if (
            schedule is not None
            and not checked
            and len(directional_values) >= RSI_WINDOW
            and timing_triggered(schedule, elapsed, progress, peak_favorable)
        ):
            checked = True
            rejected, mean, upper = reject_rsi_strength(
                np.asarray(directional_values[-RSI_WINDOW:]),
                REFERENCE_LEVEL,
                ALPHA,
                "student_t",
            )
            if rejected:
                return {
                    "pnl_atr": progress,
                    "exit_type": "RSI_EXIT",
                    "exit_m15_bar": elapsed,
                    "trigger_progress_atr": progress,
                    "rsi_mean": mean,
                    "rsi_upper_bound": upper,
                }

    return {
        "pnl_atr": direction * (last_close - trade.entry_price) / trade.barrier_atr_h3,
        "exit_type": "TIMEOUT",
        "exit_m15_bar": HORIZON_M15_BARS,
        "trigger_progress_atr": None,
        "rsi_mean": None,
        "rsi_upper_bound": None,
    }


def _run(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
    schedule: dict[str, Any] | None,
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(
            trade, positions[trade.decision_time], bid, ask, rsi_values, schedule
        )
        rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
    return pd.DataFrame(rows)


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

    baseline = _run(candidates, bid, ask, rsi_values, positions, None)
    variants = []
    for schedule in SCHEDULES:
        results = _run(candidates, bid, ask, rsi_values, positions, schedule)
        variants.append(
            {
                "schedule": schedule,
                "metrics": _period_metrics(results),
                "effect_on_original_outcomes": _period_outcome_effect(results),
            }
        )
        development = variants[-1]["metrics"]["development_2015_2020"]
        print(
            f"{schedule['name']}: development PF={development['profit_factor']:.3f} "
            f"net={development['net_atr_units']:.1f} DD={development['max_drawdown_atr_units']:.1f}"
        )

    selected = max(
        variants,
        key=lambda item: (
            item["metrics"]["development_2015_2020"]["net_atr_units"],
            -item["metrics"]["development_2015_2020"]["max_drawdown_atr_units"],
        ),
    )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "fixed_statistical_rule": {
            "indicator": "direction-aligned OANDA M15 bid-close RSI(14)",
            "window_m15_bars": RSI_WINDOW,
            "null": f"mean directional RSI >= {REFERENCE_LEVEL:.0f}",
            "alpha": ALPHA,
            "critical_distribution": "Student t with 29 degrees of freedom",
        },
        "timings": list(SCHEDULES),
        "selection_rule": "maximum 2015-2020 net ATR; lower drawdown breaks ties",
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "baseline": _period_metrics(baseline),
        "variants": variants,
        "selected_on_development": selected,
        "limitations": [
            "Timing selection creates multiple-comparison risk.",
            "The recent period has already been inspected in prior H3 studies.",
            "Adverse timing uses executable close, not an unattainable intrabar low or high.",
            "A trigger is tested once; a non-rejection is not tested again for that trade.",
            "Financing, slippage, latency, and portfolio concurrency are not included.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    recent = selected["metrics"]["recent_2021_2026"]
    print(
        f"selected={selected['schedule']['name']}; recent PF={recent['profit_factor']:.3f} "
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
