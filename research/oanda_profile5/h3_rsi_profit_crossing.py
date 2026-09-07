"""Test statistical RSI decisions at profitable H3 ATR crossings."""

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
from research.oanda_profile5.h3_rsi_path_analysis import directional_rsi
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_profit_crossing.json")
PROFIT_CROSSINGS_ATR = (0.50, 1.00, 1.50)
REFERENCE_LEVEL = 60.0
ALPHA = 0.05


def crossed_up(previous_progress: float, current_progress: float, level: float) -> bool:
    return previous_progress < level <= current_progress


def _directional_window(values: pd.Series, side: str) -> np.ndarray:
    raw = values.to_numpy(dtype=float)
    return raw if side == "BUY" else 100.0 - raw


def _simulate_trade(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    crossing_atr: float | None,
) -> dict[str, Any]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    previous_progress = 0.0
    checked = False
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
                "crossing_progress_atr": None,
                "rsi_mean": None,
                "rsi_upper_bound": None,
            }

        last_close = executable_close
        progress = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
        if (
            crossing_atr is not None
            and not checked
            and crossed_up(previous_progress, progress, crossing_atr)
        ):
            checked = True
            end = start + offset + 1
            values = rsi_values.iloc[end - RSI_WINDOW : end]
            if len(values) == RSI_WINDOW and values.notna().all():
                directional_values = _directional_window(values, trade.side)
                rejected, mean, upper = reject_rsi_strength(
                    directional_values,
                    REFERENCE_LEVEL,
                    ALPHA,
                    "student_t",
                )
                if rejected:
                    return {
                        "pnl_atr": progress,
                        "exit_type": "RSI_EXIT",
                        "exit_m15_bar": offset + 1,
                        "crossing_progress_atr": progress,
                        "rsi_mean": mean,
                        "rsi_upper_bound": upper,
                    }
        previous_progress = progress

    return {
        "pnl_atr": direction * (last_close - trade.entry_price) / trade.barrier_atr_h3,
        "exit_type": "TIMEOUT",
        "exit_m15_bar": HORIZON_M15_BARS,
        "crossing_progress_atr": None,
        "rsi_mean": None,
        "rsi_upper_bound": None,
    }


def _run(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
    crossing_atr: float | None,
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(
            trade,
            positions[trade.decision_time],
            bid,
            ask,
            rsi_values,
            crossing_atr,
        )
        rows.append(
            {
                "year": trade.year,
                "side": trade.side,
                "original_label": trade.LABEL,
                **result,
            }
        )
    return pd.DataFrame(rows)


def _grouped_metrics(results: pd.DataFrame, column: str) -> dict[str, Any]:
    return {
        str(value): _metrics(group)
        for value, group in results.groupby(column, sort=True)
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
    for crossing in PROFIT_CROSSINGS_ATR:
        results = _run(candidates, bid, ask, rsi_values, positions, crossing)
        variants.append(
            {
                "profit_crossing_atr": crossing,
                "metrics": _period_metrics(results),
                "yearly_metrics": _grouped_metrics(results, "year"),
                "side_metrics": _grouped_metrics(results, "side"),
                "effect_on_original_outcomes": _period_outcome_effect(results),
            }
        )
        development = variants[-1]["metrics"]["development_2015_2020"]
        print(
            f"crossing=+{crossing:.2f} ATR: development PF={development['profit_factor']:.3f} "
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
        "experiment": {
            "trigger": "first completed executable M15 close crossing the profit level upward",
            "profit_crossings_atr": list(PROFIT_CROSSINGS_ATR),
            "indicator_window": "latest 30 market M15 RSI(14) observations, including pre-entry history if needed",
            "null": f"mean direction-aligned RSI >= {REFERENCE_LEVEL:.0f}",
            "alpha": ALPHA,
            "critical_distribution": "Student t with 29 degrees of freedom",
            "action_on_rejection": "exit at that completed M15 executable close",
        },
        "selection_rule": "maximum 2015-2020 net ATR; lower drawdown breaks ties",
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "baseline": _period_metrics(baseline),
        "baseline_yearly_metrics": _grouped_metrics(baseline, "year"),
        "baseline_side_metrics": _grouped_metrics(baseline, "side"),
        "variants": variants,
        "selected_on_development": selected,
        "limitations": [
            "M15 OHLC cannot reconstruct an intrabar crossing decision, so this tests close crossings only.",
            "A target or stop hit within the bar resolves before the close-based RSI decision.",
            "The recent period has already been inspected in prior H3 studies.",
            "Financing, slippage, latency, and portfolio concurrency are not included.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    recent = selected["metrics"]["recent_2021_2026"]
    print(
        f"selected=+{selected['profit_crossing_atr']:.2f} ATR; "
        f"recent PF={recent['profit_factor']:.3f} net={recent['net_atr_units']:.1f} "
        f"DD={recent['max_drawdown_atr_units']:.1f} exits={recent['rsi_exits']}"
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
