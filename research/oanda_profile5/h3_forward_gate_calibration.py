"""Calibrate forward shadow trade-count gates against frozen H3 history."""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import norm, t

from research.oanda_profile5.h3_two_instrument_portfolio import (
    INSTRUMENTS,
    _load_costed_trades,
)
from research.oanda_profile5.pipeline import rfc3339


DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/forward_gate_calibration.json"
)
SAMPLE_SIZES = (50, 75, 100, 150, 250, 500, 750, 1000, 1250, 1500, 1750)
FORWARD_PF_GATE = 1.05
ONE_SIDED_ALPHA = 0.05
TARGET_POWER = 0.80


def _profit_factor(values: np.ndarray) -> float | None:
    gains = float(values[values > 0].sum())
    losses = float(-values[values < 0].sum())
    return gains / losses if losses else None


def rolling_gate_summary(trades: pd.DataFrame, sample_size: int) -> dict[str, Any]:
    if sample_size <= 1:
        raise ValueError("sample_size must exceed one trade")
    ordered = trades.sort_values(["release_time", "decision_time"]).reset_index(drop=True)
    if len(ordered) < sample_size:
        raise ValueError("sample_size exceeds available trades")
    pnl = ordered.pnl_costed_atr.to_numpy(dtype=float)
    centered = pnl - pnl.mean()
    rows = []
    for start in range(0, len(ordered) - sample_size + 1):
        end = start + sample_size
        values = pnl[start:end]
        null_values = centered[start:end]
        pf = _profit_factor(values)
        null_pf = _profit_factor(null_values)
        span_days = (
            ordered.loc[end - 1, "release_time"]
            - ordered.loc[start, "decision_time"]
        ).total_seconds() / 86400.0
        rows.append(
            {
                "net_atr": float(values.sum()),
                "profit_factor": pf,
                "gate_passed": bool(values.sum() > 0 and pf is not None and pf >= FORWARD_PF_GATE),
                "centered_null_gate_passed": bool(
                    null_values.sum() > 0
                    and null_pf is not None
                    and null_pf >= FORWARD_PF_GATE
                ),
                "span_days": span_days,
            }
        )
    frame = pd.DataFrame(rows)
    return {
        "sample_size": sample_size,
        "rolling_windows": len(frame),
        "positive_net_rate": float((frame.net_atr > 0).mean()),
        "pf_at_least_1_05_rate": float(
            (frame.profit_factor >= FORWARD_PF_GATE).mean()
        ),
        "combined_gate_pass_rate": float(frame.gate_passed.mean()),
        "centered_null_false_pass_rate": float(
            frame.centered_null_gate_passed.mean()
        ),
        "net_atr_percentiles": {
            "p05": float(frame.net_atr.quantile(0.05)),
            "median": float(frame.net_atr.median()),
            "p95": float(frame.net_atr.quantile(0.95)),
        },
        "profit_factor_percentiles": {
            "p05": float(frame.profit_factor.quantile(0.05)),
            "median": float(frame.profit_factor.median()),
            "p95": float(frame.profit_factor.quantile(0.95)),
        },
        "calendar_span_days": {
            "median": float(frame.span_days.median()),
            "p90": float(frame.span_days.quantile(0.90)),
            "maximum": float(frame.span_days.max()),
        },
    }


def normal_approximation_power(
    mean_atr: float,
    standard_deviation_atr: float,
    sample_size: int,
    alpha: float = ONE_SIDED_ALPHA,
) -> float:
    if standard_deviation_atr <= 0:
        raise ValueError("standard_deviation_atr must be positive")
    if sample_size <= 1:
        raise ValueError("sample_size must exceed one")
    if not 0 < alpha < 0.5:
        raise ValueError("alpha must be between zero and one half")
    noncentral_shift = mean_atr * math.sqrt(sample_size) / standard_deviation_atr
    return float(1.0 - norm.cdf(norm.ppf(1.0 - alpha) - noncentral_shift))


def required_sample_size_for_power(
    mean_atr: float,
    standard_deviation_atr: float,
    target_power: float = TARGET_POWER,
    alpha: float = ONE_SIDED_ALPHA,
) -> int:
    if mean_atr <= 0:
        raise ValueError("mean_atr must be positive")
    if standard_deviation_atr <= 0:
        raise ValueError("standard_deviation_atr must be positive")
    if not 0.5 < target_power < 1.0:
        raise ValueError("target_power must be between one half and one")
    if not 0 < alpha < 0.5:
        raise ValueError("alpha must be between zero and one half")
    required = (
        (norm.ppf(1.0 - alpha) + norm.ppf(target_power))
        * standard_deviation_atr
        / mean_atr
    ) ** 2
    return int(math.ceil(required))


def analyze(report_path: Path) -> dict[str, Any]:
    by_instrument = {
        instrument: _load_costed_trades(instrument, config)
        for instrument, config in INSTRUMENTS.items()
    }
    combined = pd.concat(by_instrument.values(), ignore_index=True)
    combined = combined.sort_values(["release_time", "decision_time"]).reset_index(drop=True)
    pnl = combined.pnl_costed_atr.to_numpy(dtype=float)
    mean_atr = float(pnl.mean())
    standard_deviation_atr = float(pnl.std(ddof=1))
    standard_error = standard_deviation_atr / math.sqrt(len(pnl))
    t_statistic = mean_atr / standard_error
    one_sided_p = float(1.0 - t.cdf(t_statistic, df=len(pnl) - 1))
    lower_confidence_bound = mean_atr - float(
        t.ppf(1.0 - ONE_SIDED_ALPHA, df=len(pnl) - 1)
    ) * standard_error
    required_trades = required_sample_size_for_power(mean_atr, standard_deviation_atr)
    elapsed_years = (
        combined.release_time.max() - combined.decision_time.min()
    ).total_seconds() / (365.25 * 86400.0)
    trades_per_year = len(combined) / elapsed_years
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": "frozen two-instrument uncapped H3 portfolio under current-rate cost stress",
        "purpose": "measure how noisy the proposed forward PF>=1.05 and positive-net gate is at different trade counts",
        "historical_trades": len(combined),
        "full_sample_mean_atr": mean_atr,
        "standalone_profitability_power": {
            "historical_standard_deviation_atr": standard_deviation_atr,
            "historical_naive_t_statistic": t_statistic,
            "historical_naive_one_sided_p_value": one_sided_p,
            "historical_one_sided_95pct_lower_mean_atr": lower_confidence_bound,
            "alpha": ONE_SIDED_ALPHA,
            "target_power": TARGET_POWER,
            "normal_approximation_required_trades": required_trades,
            "observed_trades_per_year": trades_per_year,
            "implied_calendar_years_at_observed_rate": required_trades / trades_per_year,
            "power_at_documented_counts": {
                str(size): normal_approximation_power(
                    mean_atr, standard_deviation_atr, size
                )
                for size in (75, 150, 250, 500, 1000, required_trades)
            },
            "decision": (
                "The 75- and 150-trade gates are operational checkpoints, not "
                "standalone statistical evidence of profitability."
            ),
        },
        "sample_sizes": {
            str(size): rolling_gate_summary(combined, size) for size in SAMPLE_SIZES
        },
        "interpretation_limits": [
            "Overlapping rolling windows are descriptive and are not independent trials.",
            "The centered historical return sequence is only an approximate no-edge null.",
            "This calibrates an operational forward-confirmation gate; it does not turn the inspected shadow interval into a new optimization set.",
            "Current financing rates are applied historically as a stress because historical side rates are unavailable.",
            "The normal-approximation power calculation treats trades as independent and the inspected historical effect as true; selection bias and regime dependence can only increase uncertainty.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for size, summary in report["sample_sizes"].items():
        print(
            f"n={size}: pass={summary['combined_gate_pass_rate']:.1%} "
            f"null_false_pass={summary['centered_null_false_pass_rate']:.1%} "
            f"median_span={summary['calendar_span_days']['median']:.0f}d"
        )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    analyze(Path(args.report))


if __name__ == "__main__":
    main()
