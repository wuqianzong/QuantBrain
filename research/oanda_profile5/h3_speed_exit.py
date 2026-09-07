"""Test a statistically gated early exit based on insufficient directional speed."""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd

from research.oanda_profile5.h3_pipeline import HORIZON_M15_BARS
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/speed_exit.json")
SPEED_WINDOW = 30
HAC_LAGS = 3
ALPHAS = (0.01, 0.025, 0.05, 0.10)
CONSECUTIVE_REJECTIONS = (1, 3)


def hac_mean_standard_error(values: np.ndarray, lags: int = HAC_LAGS) -> float:
    """Newey-West standard error for a serially correlated sample mean."""
    sample = np.asarray(values, dtype=float)
    count = len(sample)
    if count < 2:
        return math.inf
    centered = sample - sample.mean()
    long_run_variance = float(np.dot(centered, centered) / count)
    for lag in range(1, min(lags, count - 1) + 1):
        weight = 1.0 - lag / (lags + 1.0)
        covariance = float(np.dot(centered[lag:], centered[:-lag]) / count)
        long_run_variance += 2.0 * weight * covariance
    return math.sqrt(max(long_run_variance, 1e-12) / count)


def reject_sufficient_speed(
    speeds: np.ndarray,
    required_speed: float,
    alpha: float,
) -> tuple[bool, float, float]:
    """Reject H0: mean speed >= required speed using an upper confidence bound."""
    mean = float(np.mean(speeds))
    standard_error = hac_mean_standard_error(speeds)
    upper_bound = mean + NormalDist().inv_cdf(1.0 - alpha) * standard_error
    return upper_bound < required_speed, mean, upper_bound


def _simulate_trade(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    alpha: float | None,
    consecutive_required: int,
) -> dict[str, Any]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    previous_price = float(trade.entry_price)
    speeds: list[float] = []
    consecutive = 0
    last_mean = None
    last_upper = None
    last_required = None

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
                "speed_mean": last_mean,
                "speed_upper_bound": last_upper,
                "required_speed": last_required,
            }

        speeds.append(direction * (executable_close - previous_price) / trade.barrier_atr_h3)
        previous_price = executable_close
        remaining = HORIZON_M15_BARS - offset - 1
        progress = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
        if alpha is not None and len(speeds) >= SPEED_WINDOW and remaining > 0:
            required_speed = max(0.0, (2.0 - progress) / remaining)
            rejected, speed_mean, upper_bound = reject_sufficient_speed(
                np.asarray(speeds[-SPEED_WINDOW:]), required_speed, alpha
            )
            last_mean, last_upper, last_required = speed_mean, upper_bound, required_speed
            consecutive = consecutive + 1 if rejected else 0
            if consecutive >= consecutive_required:
                return {
                    "pnl_atr": progress,
                    "exit_type": "SPEED_EXIT",
                    "exit_m15_bar": offset + 1,
                    "speed_mean": speed_mean,
                    "speed_upper_bound": upper_bound,
                    "required_speed": required_speed,
                }
        else:
            consecutive = 0

    progress = direction * (previous_price - trade.entry_price) / trade.barrier_atr_h3
    return {
        "pnl_atr": progress,
        "exit_type": "TIMEOUT",
        "exit_m15_bar": HORIZON_M15_BARS,
        "speed_mean": last_mean,
        "speed_upper_bound": last_upper,
        "required_speed": last_required,
    }


def _metrics(results: pd.DataFrame) -> dict[str, Any]:
    pnl = results.pnl_atr.to_numpy()
    positive = pnl[pnl > 0].sum()
    negative = -pnl[pnl < 0].sum()
    equity = np.cumsum(pnl)
    peak = np.maximum.accumulate(np.insert(equity, 0, 0.0))[1:]
    speed_exits = results[results.exit_type == "SPEED_EXIT"]
    return {
        "trades": len(results),
        "profitable_trades": int((pnl > 0).sum()),
        "profit_factor": float(positive / negative) if negative else 99.9,
        "net_atr_units": float(pnl.sum()),
        "mean_atr_per_trade": float(pnl.mean()),
        "max_drawdown_atr_units": float(np.max(peak - equity)),
        "speed_exits": len(speed_exits),
        "speed_exit_rate": len(speed_exits) / len(results),
        "mean_speed_exit_pnl_atr": (
            float(speed_exits.pnl_atr.mean()) if len(speed_exits) else None
        ),
        "exit_types": {
            str(name): int(count) for name, count in results.exit_type.value_counts().items()
        },
    }


def _period_metrics(results: pd.DataFrame) -> dict[str, Any]:
    return {
        "all_2015_2026": _metrics(results),
        "development_2015_2020": _metrics(results[results.year <= 2020]),
        "recent_2021_2026": _metrics(results[results.year >= 2021]),
    }


def _outcome_effect(results: pd.DataFrame) -> dict[str, Any]:
    speed_exits = results[results.exit_type == "SPEED_EXIT"]
    winners = speed_exits[speed_exits.original_label == 1]
    losses = speed_exits[speed_exits.original_label == 0]
    return {
        "eventual_winners_exited_early": len(winners),
        "eventual_losses_exited_early": len(losses),
        "mean_pnl_eventual_winners_exited_early": (
            float(winners.pnl_atr.mean()) if len(winners) else None
        ),
        "mean_pnl_eventual_losses_exited_early": (
            float(losses.pnl_atr.mean()) if len(losses) else None
        ),
    }


def _period_outcome_effect(results: pd.DataFrame) -> dict[str, Any]:
    return {
        "all_2015_2026": _outcome_effect(results),
        "development_2015_2020": _outcome_effect(results[results.year <= 2020]),
        "recent_2021_2026": _outcome_effect(results[results.year >= 2021]),
    }


def analyze(source: Path, dataset: Path, report_path: Path) -> dict[str, Any]:
    candidates = pd.read_csv(dataset)
    candidates["decision_time"] = pd.to_datetime(candidates.decision_time, utc=True)
    candidates["year"] = pd.to_datetime(candidates.signal_time, utc=True).dt.year
    bid = _frame(source / "raw" / "m15_bid.csv.gz")
    ask = _frame(source / "raw" / "m15_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    positions = {timestamp: index for index, timestamp in enumerate(common)}

    variants = []
    baseline_rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(trade, positions[trade.decision_time], bid, ask, None, 1)
        baseline_rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
    baseline = pd.DataFrame(baseline_rows)

    for alpha in ALPHAS:
        for consecutive in CONSECUTIVE_REJECTIONS:
            rows = []
            for trade in candidates.itertuples(index=False):
                result = _simulate_trade(
                    trade,
                    positions[trade.decision_time],
                    bid,
                    ask,
                    alpha,
                    consecutive,
                )
                rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
            results = pd.DataFrame(rows)
            variants.append(
                {
                    "alpha": alpha,
                    "consecutive_rejections": consecutive,
                    "metrics": _period_metrics(results),
                    "effect_on_original_outcomes": _period_outcome_effect(results),
                }
            )
            recent = variants[-1]["metrics"]["recent_2021_2026"]
            print(
                f"alpha={alpha:.3f} consecutive={consecutive}: "
                f"recent PF={recent['profit_factor']:.3f} net={recent['net_atr_units']:.1f} "
                f"speed exits={recent['speed_exits']}"
            )

    report = {
        "schema_version": 2,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "hypothesis": {
            "speed": "directional executable close-to-close change per M15 bar, normalized by entry H3 ATR",
            "window_m15_bars": SPEED_WINDOW,
            "null": "mean directional speed is at least remaining target distance divided by remaining M15 bars",
            "rejection": "Newey-West upper confidence bound is below required speed",
            "hac_lags": HAC_LAGS,
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "baseline_no_speed_exit": _period_metrics(baseline),
        "variants": variants,
        "limitations": [
            "Repeated rolling tests are dependent and have no simple single-test Type-I error interpretation.",
            "A diffusion can hit a barrier even when estimated mean speed is below deterministic required speed.",
            "Financing, slippage, latency, and portfolio concurrency are not included.",
            "This full-history sensitivity report does not create a new untouched historical holdout.",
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
