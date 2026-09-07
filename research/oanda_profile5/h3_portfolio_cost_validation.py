"""Validate uncapped H3 RSI trades under concurrency and cost constraints."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_rsi_exit import RSI_PERIOD, _metrics
from research.oanda_profile5.h3_rsi_unlimited_horizon import _run
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/portfolio_cost_validation.json")
EURUSD_PIP = 0.0001
CONCURRENCY_CAPS = (1, 2, 3)
COST_SCENARIOS = (
    {"name": "embedded_spread_only", "slippage_pips_per_side": 0.0, "financing_pips_per_day": 0.0},
    {"name": "light", "slippage_pips_per_side": 0.05, "financing_pips_per_day": 0.10},
    {"name": "moderate", "slippage_pips_per_side": 0.10, "financing_pips_per_day": 0.25},
    {"name": "stress", "slippage_pips_per_side": 0.25, "financing_pips_per_day": 0.50},
)


def select_with_concurrency_cap(trades: pd.DataFrame, cap: int) -> pd.DataFrame:
    if cap < 1:
        raise ValueError("cap must be positive")
    active_until: list[pd.Timestamp] = []
    accepted = []
    for row in trades.sort_values("decision_time").itertuples():
        active_until = [timestamp for timestamp in active_until if timestamp > row.decision_time]
        if len(active_until) >= cap:
            continue
        accepted.append(row.Index)
        active_until.append(row.release_time)
    return trades.loc[accepted].sort_values("decision_time").reset_index(drop=True)


def adjusted_pnl(
    trades: pd.DataFrame,
    slippage_pips_per_side: float,
    financing_pips_per_day: float,
) -> pd.Series:
    duration_days = trades.exit_m15_bar * 0.25 / 24.0
    cost_pips = 2.0 * slippage_pips_per_side + financing_pips_per_day * duration_days
    cost_atr = cost_pips * EURUSD_PIP / trades.barrier_atr_h3
    return trades.pnl_atr - cost_atr


def _metrics_for_column(trades: pd.DataFrame, pnl_column: str) -> dict[str, Any]:
    frame = trades.copy()
    frame["pnl_atr"] = frame[pnl_column]
    return _metrics(frame)


def _yearly_metrics(trades: pd.DataFrame, pnl_column: str) -> dict[str, Any]:
    return {
        str(year): _metrics_for_column(group, pnl_column)
        for year, group in trades.groupby("year", sort=True)
    }


def _year_block_bootstrap(trades: pd.DataFrame, pnl_column: str) -> dict[str, Any]:
    annual = trades.groupby("year")[pnl_column].sum().to_numpy(dtype=float)
    generator = np.random.default_rng(20260907)
    draws = generator.choice(annual, size=(20_000, len(annual)), replace=True).mean(axis=1)
    return {
        "years": len(annual),
        "mean_annual_net_atr": float(annual.mean()),
        "annual_net_atr_95pct_bootstrap_interval": [
            float(np.quantile(draws, 0.025)),
            float(np.quantile(draws, 0.975)),
        ],
        "bootstrap_probability_mean_annual_net_positive": float((draws > 0).mean()),
    }


def _break_even_costs(trades: pd.DataFrame) -> dict[str, Any]:
    gross = float(trades.pnl_atr.sum())
    per_round_trip_pip_atr = EURUSD_PIP / trades.barrier_atr_h3
    duration_days = trades.exit_m15_bar * 0.25 / 24.0
    round_trip_pips = gross / float(per_round_trip_pip_atr.sum())
    financing_pips_per_day = gross / float((duration_days * per_round_trip_pip_atr).sum())
    return {
        "additional_round_trip_pips_at_zero_financing": round_trip_pips,
        "financing_pips_per_day_at_zero_slippage": financing_pips_per_day,
        "slippage_pips_per_side_at_zero_financing": round_trip_pips / 2.0,
    }


def _policy_report(trades: pd.DataFrame) -> dict[str, Any]:
    scenarios = {}
    for scenario in COST_SCENARIOS:
        column = f"pnl_{scenario['name']}"
        trades[column] = adjusted_pnl(
            trades,
            float(scenario["slippage_pips_per_side"]),
            float(scenario["financing_pips_per_day"]),
        )
        scenarios[scenario["name"]] = {
            "assumptions": scenario,
            "all": _metrics_for_column(trades, column),
            "development_2015_2020": _metrics_for_column(trades[trades.year <= 2020], column),
            "recent_2021_2026": _metrics_for_column(trades[trades.year >= 2021], column),
            "yearly": _yearly_metrics(trades, column),
            "year_block_bootstrap": _year_block_bootstrap(trades, column),
        }
    annual_counts = trades.groupby("year").size()
    return {
        "accepted_trades": len(trades),
        "trades_per_year": {str(year): int(count) for year, count in annual_counts.items()},
        "median_trades_per_year": float(annual_counts.median()),
        "minimum_trades_in_full_calendar_year": int(annual_counts.loc[2015:2025].min()),
        "break_even_incremental_cost": _break_even_costs(trades),
        "cost_scenarios": scenarios,
    }


def _attach_trade_times(
    candidates: pd.DataFrame,
    results: pd.DataFrame,
    index: pd.DatetimeIndex,
) -> pd.DataFrame:
    trades = results.copy()
    trades["decision_time"] = candidates.decision_time.to_numpy()
    trades["side"] = candidates.side.to_numpy()
    trades["entry_price"] = candidates.entry_price.to_numpy(dtype=float)
    trades["barrier_atr_h3"] = candidates.barrier_atr_h3.to_numpy(dtype=float)
    positions = {timestamp: position for position, timestamp in enumerate(index)}
    exit_positions = [
        positions[decision] + int(bars) - 1
        for decision, bars in zip(trades.decision_time, trades.exit_m15_bar)
    ]
    trades["exit_bar_time"] = [index[position] for position in exit_positions]
    trades["release_time"] = trades.exit_bar_time + pd.Timedelta(minutes=15)
    return trades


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
    results = _run(candidates, bid, ask, rsi_values, positions, None)
    trades = _attach_trade_times(candidates, results, common)

    policies = {"independent_reference": _policy_report(trades.copy())}
    for cap in CONCURRENCY_CAPS:
        selected = select_with_concurrency_cap(trades, cap)
        policies[f"maximum_{cap}_concurrent"] = _policy_report(selected)

    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": {
            "variant": "uncapped time and profit; -1.5 ATR stop; RSI 60 nominal 5% at +0.5 ATR rungs",
            "entry_and_exit_spread": "embedded through ask/bid executable prices",
            "release_time_assumption": "position remains active until the end of its M15 exit bar",
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "cost_scenarios": list(COST_SCENARIOS),
        "policies": policies,
        "limitations": [
            "Financing is a conservative absolute pip-per-day sensitivity, not historical OANDA debits and credits by side.",
            "Slippage is a fixed sensitivity and does not vary with volatility or market hours.",
            "Portfolio selection skips signals when the concurrency cap is full; it does not net or resize positions.",
            "Drawdown is based on realized trade exits, not synchronized mark-to-market equity.",
            "The recent period has already been inspected and is not a pristine holdout.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, policy in policies.items():
        gross = policy["cost_scenarios"]["embedded_spread_only"]
        moderate = policy["cost_scenarios"]["moderate"]
        print(
            f"{name}: trades={policy['accepted_trades']} "
            f"gross recent PF={gross['recent_2021_2026']['profit_factor']:.3f} "
            f"net={gross['recent_2021_2026']['net_atr_units']:.1f}; "
            f"moderate recent PF={moderate['recent_2021_2026']['profit_factor']:.3f} "
            f"net={moderate['recent_2021_2026']['net_atr_units']:.1f}"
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
