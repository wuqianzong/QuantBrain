"""Test repeated statistical RSI decisions at +0.5 ATR profit increments."""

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
    _metrics,
    _period_metrics,
    _period_outcome_effect,
    reject_rsi_strength,
)
from research.oanda_profile5.h3_rsi_profit_crossing import (
    _directional_window,
    crossed_up,
)
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_profit_ladder.json")
PROFIT_LEVELS_ATR = (0.50, 1.00, 1.50)
REFERENCE_LEVEL = 60.0
ALPHA_VARIANTS = (
    {"name": "nominal_5pct_each", "alpha": 0.05},
    {"name": "bonferroni_family_5pct", "alpha": 0.05 / len(PROFIT_LEVELS_ATR)},
    {"name": "strict_1pct_each", "alpha": 0.01},
)


def newly_crossed_levels(
    previous_progress: float,
    current_progress: float,
    checked_levels: set[float],
) -> list[float]:
    return [
        level
        for level in PROFIT_LEVELS_ATR
        if level not in checked_levels and crossed_up(previous_progress, current_progress, level)
    ]


def _simulate_trade(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    alpha: float | None,
) -> dict[str, Any]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    previous_progress = 0.0
    checked_levels: set[float] = set()
    last_close = float(trade.entry_price)

    for offset in range(HORIZON_M15_BARS):
        bid_bar, ask_bar = bid.iloc[start + offset], ask.iloc[start + offset]
        if is_buy:
            stop_hit = bid_bar.low <= trade.stop_loss
            target_hit = bid_bar.high >= trade.take_profit
            executable_close = float(bid_bar.close)
        else:
            stop_hit = ask_bar.high >= trade.stop_loss
            target_hit = ask_bar.low <= trade.take_profit
            executable_close = float(ask_bar.close)
        if stop_hit or target_hit:
            return {
                "pnl_atr": -1.5 if stop_hit else 2.0,
                "exit_type": "STOP" if stop_hit else "TARGET",
                "exit_m15_bar": offset + 1,
                "decision_crossing_atr": None,
                "rsi_mean": None,
                "rsi_upper_bound": None,
            }

        last_close = executable_close
        progress = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
        crossed = newly_crossed_levels(previous_progress, progress, checked_levels)
        if alpha is not None and crossed:
            checked_levels.update(crossed)
            end = start + offset + 1
            values = rsi_values.iloc[end - RSI_WINDOW : end]
            if len(values) == RSI_WINDOW and values.notna().all():
                rejected, mean, upper = reject_rsi_strength(
                    _directional_window(values, trade.side),
                    REFERENCE_LEVEL,
                    alpha,
                    "student_t",
                )
                if rejected:
                    return {
                        "pnl_atr": progress,
                        "exit_type": "RSI_EXIT",
                        "exit_m15_bar": offset + 1,
                        "decision_crossing_atr": min(crossed),
                        "rsi_mean": mean,
                        "rsi_upper_bound": upper,
                    }
        previous_progress = progress

    return {
        "pnl_atr": direction * (last_close - trade.entry_price) / trade.barrier_atr_h3,
        "exit_type": "TIMEOUT",
        "exit_m15_bar": HORIZON_M15_BARS,
        "decision_crossing_atr": None,
        "rsi_mean": None,
        "rsi_upper_bound": None,
    }


def _run(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
    alpha: float | None,
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(
            trade, positions[trade.decision_time], bid, ask, rsi_values, alpha
        )
        rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
    return pd.DataFrame(rows)


def _exit_level_counts(results: pd.DataFrame) -> dict[str, int]:
    exits = results[results.exit_type == "RSI_EXIT"]
    return {
        f"+{float(level):.2f}_atr": int(count)
        for level, count in exits.decision_crossing_atr.value_counts().sort_index().items()
    }


def _yearly_metrics(results: pd.DataFrame) -> dict[str, Any]:
    return {
        str(year): _metrics(group)
        for year, group in results.groupby("year", sort=True)
    }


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
    for configuration in ALPHA_VARIANTS:
        results = _run(
            candidates, bid, ask, rsi_values, positions, float(configuration["alpha"])
        )
        variants.append(
            {
                **configuration,
                "metrics": _period_metrics(results),
                "yearly_metrics": _yearly_metrics(results),
                "effect_on_original_outcomes": _period_outcome_effect(results),
                "exit_level_counts_all": _exit_level_counts(results),
                "exit_level_counts_development": _exit_level_counts(results[results.year <= 2020]),
                "exit_level_counts_recent": _exit_level_counts(results[results.year >= 2021]),
            }
        )
        development = variants[-1]["metrics"]["development_2015_2020"]
        recent = variants[-1]["metrics"]["recent_2021_2026"]
        print(
            f"{configuration['name']}: development PF={development['profit_factor']:.3f} "
            f"net={development['net_atr_units']:.1f}; recent PF={recent['profit_factor']:.3f} "
            f"net={recent['net_atr_units']:.1f} DD={recent['max_drawdown_atr_units']:.1f}"
        )

    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "experiment": {
            "decision_levels_atr": list(PROFIT_LEVELS_ATR),
            "decision": "at each first completed executable close crossing, continue if H0 is not rejected; otherwise exit",
            "indicator_window": "latest 30 market M15 RSI(14) observations",
            "null": f"mean direction-aligned RSI >= {REFERENCE_LEVEL:.0f}",
            "critical_distribution": "Student t with 29 degrees of freedom",
            "multiple_test_control": "nominal 5%, Bonferroni family 5%, and strict 1% compared",
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "baseline": _period_metrics(baseline),
        "baseline_yearly_metrics": _yearly_metrics(baseline),
        "variants": variants,
        "limitations": [
            "M15 data supports completed-close crossings, not tick-level decisions at the exact ATR price.",
            "A stop or target hit within a bar resolves before its close-based RSI decision.",
            "The recent period has already been inspected in prior H3 studies.",
            "Financing, slippage, latency, and portfolio concurrency are not included.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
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
