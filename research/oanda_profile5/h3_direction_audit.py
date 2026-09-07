"""Audit whether H3 adds structure beyond merely allowing a longer horizon."""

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
from research.oanda_profile5.h3_entry_sweep import _wilson_95
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import TIMEFRAMES_MINUTES, _frame, aggregate, evaluate


DEFAULT_ROOT = Path("artifacts/oanda_profile5")
DEFAULT_H3_ROOT = Path("artifacts/oanda_profile5_h3")
TIMEFRAMES = ("H1", "H2", "H3", "H4")
HORIZON_HOURS = (48, 96, 144, 192)
BREAK_EVEN_WIN_RATE = PROFILE5_STOP_ATR_MULTIPLE / (
    PROFILE5_STOP_ATR_MULTIPLE + PROFILE5_TARGET_ATR_MULTIPLE
)


def _normal_approximation_probability_above_break_even(wins: int, trades: int) -> float:
    """One-sided normal approximation, retained as a descriptive diagnostic."""
    if not trades:
        return 0.0
    observed = wins / trades
    standard_error = math.sqrt(BREAK_EVEN_WIN_RATE * (1.0 - BREAK_EVEN_WIN_RATE) / trades)
    z_score = (observed - BREAK_EVEN_WIN_RATE) / standard_error
    return 0.5 * (1.0 + math.erf(z_score / math.sqrt(2.0)))


def audit(root: Path, h3_root: Path) -> dict[str, Any]:
    bid_path, ask_path = root / "raw" / "m15_bid.csv.gz", root / "raw" / "m15_ask.csv.gz"
    bid, ask = _frame(bid_path), _frame(ask_path)
    slowest = aggregate(bid, max(TIMEFRAMES_MINUTES[name] for name in TIMEFRAMES))
    common_start = slowest.index[100]
    matrix = []
    for timeframe in TIMEFRAMES:
        for hours in HORIZON_HOURS:
            result = evaluate(bid, ask, timeframe, f"fixed-{hours}-hours", common_start)
            result["win_rate_wilson_95"] = _wilson_95(result["wins"], result["trades"])
            result["descriptive_probability_win_rate_above_break_even"] = (
                _normal_approximation_probability_above_break_even(result["wins"], result["trades"])
            )
            matrix.append(result)
            print(
                f"{timeframe} {hours}h: trades={result['trades']} "
                f"win={result['win_rate']:.2%} PF={result['profit_factor']:.3f}"
            )

    candidates = pd.read_csv(h3_root / "features" / "profile5_oanda_h3_candidates.csv.gz")
    candidates["signal_time"] = pd.to_datetime(candidates.signal_time, utc=True)
    duration_hours = (
        pd.to_datetime(candidates.label_end_time, utc=True)
        - pd.to_datetime(candidates.decision_time, utc=True)
    ).dt.total_seconds() / 3600.0
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_DIRECTION_AUDIT",
        "question": "Does H3 improve the 2-ATR hypothesis independently of its longer 48-bar horizon?",
        "common_evaluation_start": common_start.isoformat(),
        "break_even_win_rate": BREAK_EVEN_WIN_RATE,
        "source": {
            "m15_bid": {"path": str(bid_path), "sha256": sha256(bid_path)},
            "m15_ask": {"path": str(ask_path), "sha256": sha256(ask_path)},
        },
        "timeframe_horizon_matrix": matrix,
        "h3_resolution": {
            "candidates": len(candidates),
            "median_calendar_hours_to_barrier_or_timeout": float(duration_hours.median()),
            "p75_calendar_hours_to_barrier_or_timeout": float(duration_hours.quantile(0.75)),
            "p90_calendar_hours_to_barrier_or_timeout": float(duration_hours.quantile(0.90)),
            "maximum_calendar_hours": float(duration_hours.max()),
        },
        "interpretation_limits": [
            "The matrix isolates timeframe and opportunity duration, but each timeframe still has its own ATR-sized barriers.",
            "Profit factor is implied by binary target-before-stop labels rather than a portfolio equity simulation.",
            "Multiple timeframe/horizon comparisons create selection bias; near-one results are not proof of edge.",
        ],
    }
    path = h3_root / "reports" / "direction_audit.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(DEFAULT_ROOT))
    parser.add_argument("--h3-root", default=str(DEFAULT_H3_ROOT))
    args = parser.parse_args()
    audit(Path(args.source), Path(args.h3_root))

if __name__ == "__main__":
    main()
