"""Tune a one-time H3 average-RSI exit using Student-t confidence bounds."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_rsi_exit import (
    RSI_PERIOD,
    _period_metrics,
    _period_outcome_effect,
    _simulate_trade,
)
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_t_sweep.json")
REFERENCE_LEVELS = tuple(float(value) for value in range(56, 65))
ALPHAS = (0.01, 0.025, 0.05)


def _run(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
    reference: float | None,
    alpha: float,
    distribution: str,
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(
            trade,
            positions[trade.decision_time],
            bid,
            ask,
            rsi_values,
            reference,
            alpha,
            1,
            "once_at_30",
            distribution,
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

    baseline = _run(candidates, bid, ask, rsi_values, positions, None, 0.05, "student_t")
    variants = []
    for reference in REFERENCE_LEVELS:
        for alpha in ALPHAS:
            results = _run(
                candidates, bid, ask, rsi_values, positions, reference, alpha, "student_t"
            )
            variants.append(
                {
                    "reference_level": reference,
                    "alpha": alpha,
                    "degrees_of_freedom": 29,
                    "metrics": _period_metrics(results),
                    "effect_on_original_outcomes": _period_outcome_effect(results),
                }
            )
            development = variants[-1]["metrics"]["development_2015_2020"]
            print(
                f"reference={reference:.0f} alpha={alpha:.3f}: "
                f"development PF={development['profit_factor']:.3f} "
                f"net={development['net_atr_units']:.1f} DD={development['max_drawdown_atr_units']:.1f}"
            )

    selected = max(
        variants,
        key=lambda item: (
            item["metrics"]["development_2015_2020"]["net_atr_units"],
            -item["metrics"]["development_2015_2020"]["max_drawdown_atr_units"],
        ),
    )
    normal_comparator_results = _run(
        candidates,
        bid,
        ask,
        rsi_values,
        positions,
        selected["reference_level"],
        selected["alpha"],
        "normal",
    )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "experiment": {
            "schedule": "one test only after 30 completed M15 bars",
            "indicator": "direction-aligned OANDA M15 bid-close RSI(14)",
            "window": 30,
            "null": "mean directional RSI is at least the reference level",
            "critical_distribution": "Student t with 29 degrees of freedom",
            "reference_levels": list(REFERENCE_LEVELS),
            "alphas": list(ALPHAS),
            "selection_rule": "maximum 2015-2020 net ATR; lower drawdown breaks ties",
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "baseline": _period_metrics(baseline),
        "variants": variants,
        "selected_on_development": selected,
        "normal_comparator_at_selected_parameters": {
            "reference_level": selected["reference_level"],
            "alpha": selected["alpha"],
            "metrics": _period_metrics(normal_comparator_results),
        },
        "limitations": [
            "RSI values are bounded, overlapping, and dependent; Student-t is only an approximation.",
            "Newey-West lag 3 may not capture all persistence in Wilder RSI.",
            "Threshold tuning creates multiple-comparison risk even with a chronological evaluation split.",
            "The 2021-2026 period has been inspected in earlier H3 experiments and is not pristine holdout data.",
            "Financing, slippage, latency, and portfolio concurrency are not included.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    chosen_recent = selected["metrics"]["recent_2021_2026"]
    print(
        f"selected reference={selected['reference_level']:.0f} alpha={selected['alpha']:.3f}; "
        f"recent PF={chosen_recent['profit_factor']:.3f} "
        f"net={chosen_recent['net_atr_units']:.1f} DD={chosen_recent['max_drawdown_atr_units']:.1f}"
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
