"""Test an uncapped H3 runner with RSI decisions every +0.5 ATR."""

from __future__ import annotations

import argparse
import json
import math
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
    reject_rsi_strength,
)
from research.oanda_profile5.h3_rsi_profit_crossing import (
    _directional_window,
    _simulate_trade as _simulate_capped_trade,
)
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_uncapped_runner.json")
CHECKPOINT_STEP_ATR = 0.50
REFERENCE_LEVEL = 60.0
ALPHA_POLICIES = (
    "nominal_5pct_each",
    "fixed_1_67pct_each",
    "strict_1pct_each",
    "alpha_spending_family_5pct",
)


def alpha_for_checkpoint(policy: str, checkpoint_number: int) -> float:
    if checkpoint_number < 1:
        raise ValueError("checkpoint_number must be positive")
    if policy == "nominal_5pct_each":
        return 0.05
    if policy == "fixed_1_67pct_each":
        return 0.05 / 3.0
    if policy == "strict_1pct_each":
        return 0.01
    if policy == "alpha_spending_family_5pct":
        # Sum from k=1 to infinity of 1/(k(k+1)) equals one.
        return 0.05 / (checkpoint_number * (checkpoint_number + 1.0))
    raise ValueError(f"Unsupported alpha policy: {policy}")


def highest_new_checkpoint(progress_atr: float, next_checkpoint_number: int) -> int | None:
    reached = math.floor((progress_atr + 1e-12) / CHECKPOINT_STEP_ATR)
    return reached if reached >= next_checkpoint_number else None


def _simulate_trade(
    trade: Any,
    start: int,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    alpha_policy: str | None,
) -> dict[str, Any]:
    is_buy = trade.side == "BUY"
    direction = 1.0 if is_buy else -1.0
    next_checkpoint = 1
    tests = 0
    highest_checkpoint = 0
    last_close = float(trade.entry_price)

    for offset in range(HORIZON_M15_BARS):
        bid_bar, ask_bar = bid.iloc[start + offset], ask.iloc[start + offset]
        if is_buy:
            stop_hit = bid_bar.low <= trade.stop_loss
            executable_close = float(bid_bar.close)
        else:
            stop_hit = ask_bar.high >= trade.stop_loss
            executable_close = float(ask_bar.close)
        if stop_hit:
            return {
                "pnl_atr": -1.5,
                "exit_type": "STOP",
                "exit_m15_bar": offset + 1,
                "decision_checkpoint_atr": None,
                "checkpoint_tests": tests,
                "highest_checkpoint_atr": highest_checkpoint * CHECKPOINT_STEP_ATR,
                "rsi_mean": None,
                "rsi_upper_bound": None,
            }

        last_close = executable_close
        progress = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
        reached = highest_new_checkpoint(progress, next_checkpoint)
        if reached is not None:
            highest_checkpoint = max(highest_checkpoint, reached)
            next_checkpoint = reached + 1
            if alpha_policy is not None:
                end = start + offset + 1
                values = rsi_values.iloc[end - RSI_WINDOW : end]
                if len(values) == RSI_WINDOW and values.notna().all():
                    tests += 1
                    alpha = alpha_for_checkpoint(alpha_policy, reached)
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
                            "decision_checkpoint_atr": reached * CHECKPOINT_STEP_ATR,
                            "checkpoint_tests": tests,
                            "highest_checkpoint_atr": highest_checkpoint * CHECKPOINT_STEP_ATR,
                            "rsi_mean": mean,
                            "rsi_upper_bound": upper,
                        }

    return {
        "pnl_atr": direction * (last_close - trade.entry_price) / trade.barrier_atr_h3,
        "exit_type": "TIMEOUT",
        "exit_m15_bar": HORIZON_M15_BARS,
        "decision_checkpoint_atr": None,
        "checkpoint_tests": tests,
        "highest_checkpoint_atr": highest_checkpoint * CHECKPOINT_STEP_ATR,
        "rsi_mean": None,
        "rsi_upper_bound": None,
    }


def _run(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
    alpha_policy: str | None,
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_trade(
            trade, positions[trade.decision_time], bid, ask, rsi_values, alpha_policy
        )
        rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
    return pd.DataFrame(rows)


def _run_capped_reference(
    candidates: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    rsi_values: pd.Series,
    positions: dict[Any, int],
) -> pd.DataFrame:
    rows = []
    for trade in candidates.itertuples(index=False):
        result = _simulate_capped_trade(
            trade, positions[trade.decision_time], bid, ask, rsi_values, None
        )
        rows.append({"year": trade.year, "original_label": trade.LABEL, **result})
    return pd.DataFrame(rows)


def _pnl_distribution(results: pd.DataFrame) -> dict[str, Any]:
    pnl = results.pnl_atr
    return {
        "win_rate": float((pnl > 0).mean()),
        "median_atr": float(pnl.median()),
        "p90_atr": float(pnl.quantile(0.90)),
        "p95_atr": float(pnl.quantile(0.95)),
        "p99_atr": float(pnl.quantile(0.99)),
        "maximum_atr": float(pnl.max()),
        "trades_above_2_atr": int((pnl > 2.0).sum()),
        "trades_above_3_atr": int((pnl > 3.0).sum()),
        "trades_above_5_atr": int((pnl > 5.0).sum()),
    }


def _period_distributions(results: pd.DataFrame) -> dict[str, Any]:
    return {
        "all_2015_2026": _pnl_distribution(results),
        "development_2015_2020": _pnl_distribution(results[results.year <= 2020]),
        "recent_2021_2026": _pnl_distribution(results[results.year >= 2021]),
    }


def _exit_checkpoint_counts(results: pd.DataFrame) -> dict[str, int]:
    exits = results[results.exit_type == "RSI_EXIT"]
    return {
        f"+{float(level):.2f}_atr": int(count)
        for level, count in exits.decision_checkpoint_atr.value_counts().sort_index().items()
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

    capped_reference = _run_capped_reference(candidates, bid, ask, rsi_values, positions)
    uncapped_baseline = _run(candidates, bid, ask, rsi_values, positions, None)
    variants = []
    for policy in ALPHA_POLICIES:
        results = _run(candidates, bid, ask, rsi_values, positions, policy)
        variants.append(
            {
                "alpha_policy": policy,
                "metrics": _period_metrics(results),
                "pnl_distribution": _period_distributions(results),
                "yearly_metrics": _yearly_metrics(results),
                "exit_checkpoint_counts": _exit_checkpoint_counts(results),
            }
        )
        development = variants[-1]["metrics"]["development_2015_2020"]
        recent = variants[-1]["metrics"]["recent_2021_2026"]
        print(
            f"{policy}: development PF={development['profit_factor']:.3f} "
            f"net={development['net_atr_units']:.1f}; recent PF={recent['profit_factor']:.3f} "
            f"net={recent['net_atr_units']:.1f} DD={recent['max_drawdown_atr_units']:.1f}"
        )

    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "experiment": {
            "take_profit": None,
            "stop_loss_atr": -1.5,
            "maximum_holding_period": "48 H3 bars / 576 M15 bars",
            "checkpoint_step_atr": CHECKPOINT_STEP_ATR,
            "decision": "at each newly reached +0.5 ATR close rung, exit if H0 is rejected; otherwise continue uncapped",
            "null": f"mean of latest 30 direction-aligned M15 RSI(14) values >= {REFERENCE_LEVEL:.0f}",
            "critical_distribution": "Student t with 29 degrees of freedom",
            "alpha_policies": list(ALPHA_POLICIES),
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "original_capped_reference": {
            "metrics": _period_metrics(capped_reference),
            "pnl_distribution": _period_distributions(capped_reference),
        },
        "uncapped_without_rsi_exit": {
            "metrics": _period_metrics(uncapped_baseline),
            "pnl_distribution": _period_distributions(uncapped_baseline),
            "yearly_metrics": _yearly_metrics(uncapped_baseline),
        },
        "variants": variants,
        "limitations": [
            "The original labels end at +2 ATR, so uncapped outcomes are newly simulated rather than inferred from LABEL.",
            "M15 data supports completed-close checkpoints, not exact tick-level decisions at each rung.",
            "There is no take-profit; unresolved trades exit at the 144-hour horizon close.",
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
