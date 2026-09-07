"""Find robust H3 Profile 5 entry-depth filters without test-period tuning."""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.strategies.profile5 import (
    PROFILE5_STOP_ATR_MULTIPLE,
    PROFILE5_TARGET_ATR_MULTIPLE,
)
from quantbrain.strategies.profile5_h3 import PROFILE5_H3_SCHEMA, PROFILE5_H3_STRATEGY_ID
from research.oanda_profile5.pipeline import rfc3339, sha256


DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/entry_trigger_sweep.json")
THRESHOLDS = (0.0, 0.025, 0.05, 0.075, 0.10, 0.15, 0.20, 0.30, 0.40, 0.50, 0.75, 1.0, 1.5, 2.0)
DEVELOPMENT_END_YEAR = 2020
MINIMUM_DEVELOPMENT_TRADES = 200
BREAKOUT_RANGES = ((0.0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.0), (1.0, 1.5), (1.5, 2.0), (2.0, None))


def _wilson_95(wins: int, trades: int) -> list[float] | None:
    if not trades:
        return None
    z = 1.95996398454
    rate = wins / trades
    denominator = 1.0 + z * z / trades
    center = (rate + z * z / (2.0 * trades)) / denominator
    half_width = z * math.sqrt(
        rate * (1.0 - rate) / trades + z * z / (4.0 * trades * trades)
    ) / denominator
    return [center - half_width, center + half_width]


def metrics(frame: pd.DataFrame) -> dict[str, Any]:
    trades = len(frame)
    wins = int(frame.LABEL.sum())
    losses = trades - wins
    yearly = []
    for year, group in frame.groupby(frame.signal_time.dt.year):
        year_trades = len(group)
        year_wins = int(group.LABEL.sum())
        year_losses = year_trades - year_wins
        yearly.append(
            {
                "year": int(year),
                "trades": year_trades,
                "win_rate": year_wins / year_trades,
                "implied_profit_factor": (
                    year_wins * PROFILE5_TARGET_ATR_MULTIPLE
                    / (year_losses * PROFILE5_STOP_ATR_MULTIPLE)
                    if year_losses
                    else 99.9
                ),
            }
        )
    return {
        "trades": trades,
        "wins": wins,
        "win_rate": wins / trades if trades else None,
        "win_rate_wilson_95": _wilson_95(wins, trades),
        "implied_profit_factor": (
            wins * PROFILE5_TARGET_ATR_MULTIPLE
            / (losses * PROFILE5_STOP_ATR_MULTIPLE)
            if losses
            else (99.9 if wins else None)
        ),
        "yearly": yearly,
    }


def analyze(dataset: Path, report_path: Path) -> dict[str, Any]:
    frame = pd.read_csv(dataset)
    frame["signal_time"] = pd.to_datetime(frame.signal_time, utc=True)
    development = frame[frame.signal_time.dt.year <= DEVELOPMENT_END_YEAR]
    test = frame[frame.signal_time.dt.year > DEVELOPMENT_END_YEAR]
    rows = []
    for threshold in THRESHOLDS:
        dev_selected = development[development.breakout_atr >= threshold]
        test_selected = test[test.breakout_atr >= threshold]
        rows.append(
            {
                "minimum_breakout_atr": threshold,
                "development_2015_2020": metrics(dev_selected),
                "untouched_test_2021_2026": metrics(test_selected),
            }
        )

    eligible = [
        row
        for row in rows
        if row["development_2015_2020"]["trades"] >= MINIMUM_DEVELOPMENT_TRADES
    ]
    selected = max(
        eligible,
        key=lambda row: (
            row["development_2015_2020"]["implied_profit_factor"],
            row["development_2015_2020"]["trades"],
        ),
    )
    quantiles = frame.breakout_atr.quantile([0, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99, 1.0])
    ranges = []
    for lower, upper in BREAKOUT_RANGES:
        mask = frame.breakout_atr >= lower
        if upper is not None:
            mask &= frame.breakout_atr < upper
        selected_range = frame[mask]
        ranges.append(
            {
                "minimum_breakout_atr": lower,
                "maximum_breakout_atr_exclusive": upper,
                "all_years": metrics(selected_range),
                "development_2015_2020": metrics(
                    selected_range[selected_range.signal_time.dt.year <= DEVELOPMENT_END_YEAR]
                ),
                "test_2021_2026": metrics(
                    selected_range[selected_range.signal_time.dt.year > DEVELOPMENT_END_YEAR]
                ),
            }
        )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy_id": PROFILE5_H3_STRATEGY_ID,
        "strategy_schema": PROFILE5_H3_SCHEMA,
        "question": "minimum close distance beyond the signal-side Bollinger band, in H3 ATR",
        "selection_contract": {
            "development_years": "2015-2020",
            "untouched_test_years": "2021-2026",
            "minimum_development_trades": MINIMUM_DEVELOPMENT_TRADES,
            "selection_rule": "highest development implied PF among predeclared nested thresholds",
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(frame)},
        "breakout_atr_quantiles": {str(key): float(value) for key, value in quantiles.items()},
        "breakout_ranges": ranges,
        "thresholds": rows,
        "development_selected_threshold": selected["minimum_breakout_atr"],
        "development_selected_result": selected,
        "two_atr_diagnostic": next(
            row for row in rows if row["minimum_breakout_atr"] == 2.0
        ),
        "limitations": [
            "This is a nested one-dimensional filter sweep, not a complete execution backtest.",
            "The test period is evaluated once for diagnosis and must not be used to retune the threshold repeatedly.",
            "Financing, slippage, latency, and rejected orders are not simulated.",
        ],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "breakout_atr_quantiles": report["breakout_atr_quantiles"],
                "development_selected_threshold": report["development_selected_threshold"],
                "development_selected_result": report["development_selected_result"],
                "two_atr_diagnostic": report["two_atr_diagnostic"],
            },
            indent=2,
        )
    )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    analyze(Path(args.dataset), Path(args.report))


if __name__ == "__main__":
    main()
