"""Test post-exit cooldowns for the one-position uncapped H3 RSI strategy."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_portfolio_cost_validation import (
    _attach_trade_times,
    _metrics_for_column,
    adjusted_pnl,
)
from research.oanda_profile5.h3_rsi_exit import RSI_PERIOD
from research.oanda_profile5.h3_rsi_unlimited_horizon import _run
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/portfolio_cooldown_sweep.json")
COOLDOWN_HOURS = (0, 3, 6, 12, 24, 48, 72)
COST_CASES = (
    {"name": "embedded_spread_only", "slippage_pips_per_side": 0.0, "financing_pips_per_day": 0.0},
    {"name": "moderate", "slippage_pips_per_side": 0.10, "financing_pips_per_day": 0.25},
    {"name": "stress", "slippage_pips_per_side": 0.25, "financing_pips_per_day": 0.50},
)


def select_one_position_with_cooldown(
    trades: pd.DataFrame, cooldown_hours: int
) -> pd.DataFrame:
    if cooldown_hours < 0:
        raise ValueError("cooldown_hours cannot be negative")
    next_entry_time: pd.Timestamp | None = None
    accepted = []
    cooldown = pd.Timedelta(hours=cooldown_hours)
    for row in trades.sort_values("decision_time").itertuples():
        if next_entry_time is not None and row.decision_time < next_entry_time:
            continue
        accepted.append(row.Index)
        next_entry_time = row.release_time + cooldown
    return trades.loc[accepted].sort_values("decision_time").reset_index(drop=True)


def _scenario_metrics(trades: pd.DataFrame, cost: dict[str, Any]) -> dict[str, Any]:
    frame = trades.copy()
    frame["net_pnl_atr"] = adjusted_pnl(
        frame,
        float(cost["slippage_pips_per_side"]),
        float(cost["financing_pips_per_day"]),
    )
    return {
        "all": _metrics_for_column(frame, "net_pnl_atr"),
        "development_2015_2020": _metrics_for_column(
            frame[frame.year <= 2020], "net_pnl_atr"
        ),
        "recent_2021_2026": _metrics_for_column(
            frame[frame.year >= 2021], "net_pnl_atr"
        ),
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
    results = _run(candidates, bid, ask, rsi_values, positions, None)
    all_trades = _attach_trade_times(candidates, results, common)

    variants = []
    for hours in COOLDOWN_HOURS:
        selected = select_one_position_with_cooldown(all_trades, hours)
        counts = selected.groupby("year").size()
        scenarios = {
            cost["name"]: _scenario_metrics(selected, cost) for cost in COST_CASES
        }
        moderate_dev = scenarios["moderate"]["development_2015_2020"]
        variants.append(
            {
                "cooldown_hours": hours,
                "accepted_trades": len(selected),
                "trades_per_year": {str(year): int(count) for year, count in counts.items()},
                "minimum_full_year_trades": int(counts.loc[2015:2025].min()),
                "moderate_development_return_drawdown_score": (
                    moderate_dev["net_atr_units"] / moderate_dev["max_drawdown_atr_units"]
                ),
                "cost_scenarios": scenarios,
            }
        )
        recent = scenarios["moderate"]["recent_2021_2026"]
        print(
            f"cooldown={hours}h trades={len(selected)} min/year={counts.loc[2015:2025].min()} "
            f"dev score={variants[-1]['moderate_development_return_drawdown_score']:.3f}; "
            f"recent PF={recent['profit_factor']:.3f} net={recent['net_atr_units']:.1f}"
        )

    eligible = [item for item in variants if item["minimum_full_year_trades"] >= 50]
    selected = max(
        eligible,
        key=lambda item: item["moderate_development_return_drawdown_score"],
    )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": "one position, unlimited runner, constant RSI 60 at +0.5 ATR rungs",
        "cooldown_hours": list(COOLDOWN_HOURS),
        "selection_rule": "highest moderate-cost 2015-2020 net-ATR/max-realized-drawdown with at least 50 trades in every full year",
        "cost_cases": list(COST_CASES),
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "candidate_trades": len(all_trades)},
        "variants": variants,
        "selected_on_development": selected,
        "limitations": [
            "Selection uses realized-exit drawdown; the selected policy still requires mark-to-market verification.",
            "Cooldowns are a small parameter sweep and create selection risk.",
            "Historical side-specific financing remains unavailable.",
            "The recent period is not a pristine holdout.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    chosen_recent = selected["cost_scenarios"]["moderate"]["recent_2021_2026"]
    print(
        f"selected={selected['cooldown_hours']}h; recent PF={chosen_recent['profit_factor']:.3f} "
        f"net={chosen_recent['net_atr_units']:.1f}"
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
