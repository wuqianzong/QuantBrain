"""Run the frozen uncapped H3/RSI rule on a separately built OANDA instrument."""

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
    select_with_concurrency_cap,
)
from research.oanda_profile5.h3_financing_calibration import (
    financing_adjusted_pnl,
    financing_days_held,
)
from research.oanda_profile5.h3_rsi_exit import RSI_PERIOD, _metrics
from research.oanda_profile5.h3_rsi_unlimited_horizon import _run
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


CURRENT_COST_SNAPSHOTS = {
    "USD_JPY": {
        "observed_at": "2026-09-07",
        "annual_rates": {"BUY": 0.0204, "SELL": -0.0356},
        "conversion_mid": (156.234 + 156.273) / 2.0,
        "pip_size": 0.01,
        "slippage_pips_per_side": 0.10,
    }
}


def _periods(trades: pd.DataFrame) -> dict[str, Any]:
    midpoint = 2021
    realized = trades[trades.exit_type != "CENSORED"]
    before = realized[realized.year < midpoint]
    after = realized[realized.year >= midpoint]
    return {
        "censored_trades": int((trades.exit_type == "CENSORED").sum()),
        "all": _metrics(realized) if len(realized) else None,
        "2015_2020": _metrics(before) if len(before) else None,
        "2021_2026": _metrics(after) if len(after) else None,
        "yearly": {
            str(year): _metrics(group)
            for year, group in realized.groupby("year", sort=True)
        },
    }


def analyze(
    source: Path,
    dataset: Path,
    report_path: Path,
    instrument: str,
) -> dict[str, Any]:
    candidates = pd.read_csv(dataset)
    candidates["decision_time"] = pd.to_datetime(candidates.decision_time, utc=True)
    candidates["year"] = pd.to_datetime(candidates.signal_time, utc=True).dt.year
    bid = _frame(source / "raw" / "m15_bid.csv.gz")
    ask = _frame(source / "raw" / "m15_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    rsi_values = pd.Series(rsi(bid.close.to_list(), RSI_PERIOD), index=common, dtype=float)
    positions = {timestamp: index for index, timestamp in enumerate(common)}
    results = _run(candidates, bid, ask, rsi_values, positions, None)
    all_trades = _attach_trade_times(candidates, results, common)
    one_position = select_with_concurrency_cap(all_trades, 1)
    cost_snapshot = CURRENT_COST_SNAPSHOTS.get(instrument)
    current_cost_result = None
    if cost_snapshot is not None:
        costed = one_position.copy()
        costed["financing_days"] = [
            financing_days_held(entry, release)
            for entry, release in zip(costed.decision_time, costed.release_time)
        ]
        costed["pnl_atr"] = financing_adjusted_pnl(
            costed,
            rates=cost_snapshot["annual_rates"],
            conversion_price=float(cost_snapshot["conversion_mid"]),
            slippage_pips_per_side=float(cost_snapshot["slippage_pips_per_side"]),
            pip_size=float(cost_snapshot["pip_size"]),
        )
        current_cost_result = {
            "snapshot": cost_snapshot,
            "normal_weekly_rollover_schedule": True,
            "periods": _periods(costed),
        }

    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "FROZEN_RULE_REPLICATION",
        "instrument": instrument,
        "strategy": (
            "fresh H3 bid Bollinger 20/2 breakout; next H3 executable open; "
            "-1.5 H3 ATR stop; no profit/time cap; constant RSI-60 Student-t/HAC "
            "exit at newly reached +0.5 ATR close rungs"
        ),
        "retuned_for_instrument": False,
        "dataset": {
            "path": str(dataset),
            "sha256": sha256(dataset),
            "candidate_trades": len(candidates),
        },
        "independent_reference": _periods(all_trades),
        "maximum_one_position": _periods(one_position),
        "maximum_one_position_current_rate_stress": current_cost_result,
        "trade_count": {
            "accepted": len(one_position),
            "yearly": {
                str(year): int(count)
                for year, count in one_position.groupby("year").size().items()
            },
        },
        "limitations": [
            "Bid/ask spread is embedded; the gross result excludes added slippage and financing.",
            "When a current-rate stress is present, it applies one 2026 rate snapshot to all years and is not historical financing.",
            "This is a falsification test of rule portability, not permission to trade the new instrument.",
            "The 2021 split is fixed to match the EUR/USD study and was not selected from this instrument.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    full = report["maximum_one_position"]["all"]
    recent = report["maximum_one_position"]["2021_2026"]
    print(
        f"{instrument} frozen one-position: trades={len(one_position)} "
        f"full PF={full['profit_factor']:.3f} net={full['net_atr_units']:.1f}; "
        f"recent PF={recent['profit_factor']:.3f} net={recent['net_atr_units']:.1f}"
    )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instrument", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    analyze(Path(args.source), Path(args.dataset), Path(args.report), args.instrument)


if __name__ == "__main__":
    main()
