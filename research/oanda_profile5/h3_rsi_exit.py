"""Backtest a statistically gated H3 early exit based on average M15 RSI."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import t as student_t

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_pipeline import HORIZON_M15_BARS
from research.oanda_profile5.h3_rsi_path_analysis import directional_rsi
from research.oanda_profile5.h3_speed_exit import hac_mean_standard_error
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_exit.json")
RSI_PERIOD = 14
RSI_WINDOW = 30
HAC_LAGS = 3
REFERENCE_LEVELS = (50.0, 55.0, 60.0)
ALPHAS = (0.01, 0.05)
CONSECUTIVE_REJECTIONS = (1, 3)


def reject_rsi_strength(
    directional_values: np.ndarray,
    reference_level: float,
    alpha: float,
    critical_distribution: str = "normal",
) -> tuple[bool, float, float]:
    """Reject H0: mean directional RSI >= reference using an upper bound."""
    values = np.asarray(directional_values, dtype=float)
    mean = float(values.mean())
    standard_error = hac_mean_standard_error(values, HAC_LAGS)
    if critical_distribution == "normal":
        critical_value = NormalDist().inv_cdf(1.0 - alpha)
    elif critical_distribution == "student_t":
        critical_value = float(student_t.ppf(1.0 - alpha, df=len(values) - 1))
    else:
        raise ValueError(f"Unsupported critical distribution: {critical_distribution}")
    upper_bound = mean + critical_value * standard_error
    return upper_bound < reference_level, mean, upper_bound


def _simulate_trade(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    reference_level: float | None,
    alpha: float,
    consecutive_required: int,
    schedule: str,
    critical_distribution: str = "normal",
) -> dict[str, Any]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    directional_values: list[float] = []
    consecutive = 0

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
                "rsi_mean": None,
                "rsi_upper_bound": None,
            }

        raw_rsi = rsi_values.iloc[start + offset]
        if pd.notna(raw_rsi):
            directional_values.append(directional_rsi(float(raw_rsi), trade.side))
        should_test = schedule == "rolling" or offset + 1 == RSI_WINDOW
        if reference_level is not None and len(directional_values) >= RSI_WINDOW and should_test:
            rejected, mean, upper_bound = reject_rsi_strength(
                np.asarray(directional_values[-RSI_WINDOW:]),
                reference_level,
                alpha,
                critical_distribution,
            )
            consecutive = consecutive + 1 if rejected else 0
            if consecutive >= consecutive_required:
                progress = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
                return {
                    "pnl_atr": progress,
                    "exit_type": "RSI_EXIT",
                    "exit_m15_bar": offset + 1,
                    "rsi_mean": mean,
                    "rsi_upper_bound": upper_bound,
                }
        else:
            consecutive = 0

    final_close = float(
        bid.iloc[start + HORIZON_M15_BARS - 1].close
        if is_buy
        else ask.iloc[start + HORIZON_M15_BARS - 1].close
    )
    return {
        "pnl_atr": direction * (final_close - trade.entry_price) / trade.barrier_atr_h3,
        "exit_type": "TIMEOUT",
        "exit_m15_bar": HORIZON_M15_BARS,
        "rsi_mean": None,
        "rsi_upper_bound": None,
    }


def _metrics(results: pd.DataFrame) -> dict[str, Any]:
    pnl = results.pnl_atr.to_numpy()
    positive = pnl[pnl > 0].sum()
    negative = -pnl[pnl < 0].sum()
    equity = np.cumsum(pnl)
    peak = np.maximum.accumulate(np.insert(equity, 0, 0.0))[1:]
    exits = results[results.exit_type == "RSI_EXIT"]
    return {
        "trades": len(results),
        "profitable_trades": int((pnl > 0).sum()),
        "profit_factor": float(positive / negative) if negative else 99.9,
        "net_atr_units": float(pnl.sum()),
        "mean_atr_per_trade": float(pnl.mean()),
        "max_drawdown_atr_units": float(np.max(peak - equity)),
        "rsi_exits": len(exits),
        "rsi_exit_rate": len(exits) / len(results),
        "mean_rsi_exit_pnl_atr": float(exits.pnl_atr.mean()) if len(exits) else None,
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
    exits = results[results.exit_type == "RSI_EXIT"]
    winners = exits[exits.original_label == 1]
    losses = exits[exits.original_label == 0]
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
    rsi_values = pd.Series(rsi(bid.close.to_list(), RSI_PERIOD), index=bid.index, dtype=float)
    positions = {timestamp: index for index, timestamp in enumerate(common)}

    baseline_rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(
            trade, positions[trade.decision_time], bid, ask, rsi_values, None, 0.05, 1, "rolling"
        )
        baseline_rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
    baseline = pd.DataFrame(baseline_rows)

    variants = []
    for reference in REFERENCE_LEVELS:
        for alpha in ALPHAS:
            for consecutive in CONSECUTIVE_REJECTIONS:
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
                        consecutive,
                        "rolling",
                    )
                    rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
                results = pd.DataFrame(rows)
                variant = {
                    "reference_level": reference,
                    "alpha": alpha,
                    "consecutive_rejections": consecutive,
                    "schedule": "rolling",
                    "metrics": _period_metrics(results),
                    "effect_on_original_outcomes": _period_outcome_effect(results),
                }
                variants.append(variant)
                recent = variant["metrics"]["recent_2021_2026"]
                print(
                    f"reference={reference:.0f} alpha={alpha:.2f} consecutive={consecutive}: "
                    f"recent PF={recent['profit_factor']:.3f} "
                    f"net={recent['net_atr_units']:.1f} exits={recent['rsi_exits']}"
                )

    for reference in REFERENCE_LEVELS:
        for alpha in ALPHAS:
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
                )
                rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
            results = pd.DataFrame(rows)
            variant = {
                "reference_level": reference,
                "alpha": alpha,
                "consecutive_rejections": 1,
                "schedule": "once_at_30",
                "metrics": _period_metrics(results),
                "effect_on_original_outcomes": _period_outcome_effect(results),
            }
            variants.append(variant)
            recent = variant["metrics"]["recent_2021_2026"]
            print(
                f"once@30 reference={reference:.0f} alpha={alpha:.2f}: "
                f"recent PF={recent['profit_factor']:.3f} "
                f"net={recent['net_atr_units']:.1f} exits={recent['rsi_exits']}"
            )

    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "hypothesis": {
            "indicator": "OANDA M15 bid-close RSI(14)",
            "direction_alignment": "BUY uses RSI; SELL uses 100-RSI",
            "window_m15_bars": RSI_WINDOW,
            "null": "mean directional RSI is at least the reference level",
            "rejection": "Newey-West upper confidence bound is below the reference level",
            "hac_lags": HAC_LAGS,
            "primary_reference_level": 60.0,
            "sensitivity_reference_levels": [50.0, 55.0],
            "schedules": [
                "rolling after every completed M15 bar from bar 30 onward",
                "one test only after M15 bar 30",
            ],
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "baseline_no_rsi_exit": _period_metrics(baseline),
        "variants": variants,
        "limitations": [
            "Repeated rolling tests are dependent and inflate the chance of an eventual rejection.",
            "RSI observations overlap and are bounded; the Newey-West normal approximation is imperfect.",
            "The sensitivity grid and full-history report do not create a new untouched holdout.",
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
