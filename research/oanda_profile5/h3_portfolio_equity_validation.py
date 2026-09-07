"""Build mark-to-market equity curves for the one-position uncapped H3 runner."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_portfolio_cost_validation import (
    EURUSD_PIP,
    _attach_trade_times,
    select_with_concurrency_cap,
)
from research.oanda_profile5.h3_financing_calibration import (
    CURRENT_ANNUAL_RATES,
    NORMAL_FINANCING_DAYS,
    OBSERVED_MID,
    ROLLOVER_TIMEZONE,
    annual_rate_to_pips_per_financing_day,
    financing_days_held,
)
from research.oanda_profile5.h3_rsi_exit import RSI_PERIOD
from research.oanda_profile5.h3_rsi_unlimited_horizon import _run
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/portfolio_equity_validation.json")
RISK_FRACTIONS = (0.0025, 0.005, 0.01)
COST_CASES = (
    {"name": "embedded_spread_only", "slippage_pips_per_side": 0.0, "financing_pips_per_day": 0.0},
    {"name": "moderate", "slippage_pips_per_side": 0.10, "financing_pips_per_day": 0.25},
    {"name": "stress", "slippage_pips_per_side": 0.25, "financing_pips_per_day": 0.50},
    {
        "name": "current_oanda_rates",
        "slippage_pips_per_side": 0.10,
        "financing_pips_per_day": None,
        "annual_rates": CURRENT_ANNUAL_RATES,
        "conversion_price": OBSERVED_MID,
    },
)


def marked_pnl_atr(
    trade: Any,
    offset: int,
    bid_bar: Any,
    ask_bar: Any,
    slippage_pips_per_side: float,
    financing_pips_per_day: float | None,
    annual_rates: dict[str, float] | None = None,
    conversion_price: float = OBSERVED_MID,
    charged_financing_days: int | None = None,
    pip_size: float = EURUSD_PIP,
) -> float:
    if offset + 1 == trade.exit_m15_bar and trade.exit_type == "STOP":
        gross = -1.5
    else:
        direction = 1.0 if trade.side == "BUY" else -1.0
        executable_close = float(bid_bar.close if trade.side == "BUY" else ask_bar.close)
        gross = direction * (executable_close - trade.entry_price) / trade.barrier_atr_h3
    slippage_pips = 2.0 * slippage_pips_per_side
    if annual_rates is None:
        if financing_pips_per_day is None:
            raise ValueError("fixed financing cost or annual rates are required")
        elapsed_days = (offset + 1) * 0.25 / 24.0
        financing_pips = -financing_pips_per_day * elapsed_days
    else:
        if charged_financing_days is None:
            mark_release = pd.Timestamp(bid_bar.name) + pd.Timedelta(minutes=15)
            charged_financing_days = financing_days_held(
                trade.decision_time, mark_release
            )
        financing_pips = charged_financing_days * annual_rate_to_pips_per_financing_day(
            annual_rates[trade.side], conversion_price, pip_size
        )
    return gross + (financing_pips - slippage_pips) * pip_size / trade.barrier_atr_h3


def _equity_curve(
    trades: pd.DataFrame,
    bid: pd.DataFrame,
    ask: pd.DataFrame,
    positions: dict[pd.Timestamp, int],
    risk_fraction: float,
    slippage_pips_per_side: float,
    financing_pips_per_day: float | None,
    annual_rates: dict[str, float] | None = None,
    conversion_price: float = OBSERVED_MID,
) -> dict[str, Any]:
    equity = 1.0
    peak = 1.0
    maximum_drawdown = 0.0
    marks = 0
    for trade in trades.itertuples(index=False):
        entry_equity = equity
        start = positions[trade.decision_time]
        charged_financing_days = 0
        for offset in range(int(trade.exit_m15_bar)):
            bar = bid.iloc[start + offset]
            if annual_rates is not None:
                bar_time_local = pd.Timestamp(bar.name).tz_convert(ROLLOVER_TIMEZONE)
                if (
                    bar_time_local.hour == 17
                    and bar_time_local.minute == 0
                    and pd.Timestamp(bar.name) > trade.decision_time
                ):
                    charged_financing_days += NORMAL_FINANCING_DAYS[
                        bar_time_local.day_name().upper()
                    ]
            net_atr = marked_pnl_atr(
                trade,
                offset,
                bar,
                ask.iloc[start + offset],
                slippage_pips_per_side,
                financing_pips_per_day,
                annual_rates,
                conversion_price,
                charged_financing_days if annual_rates is not None else None,
            )
            marked_equity = entry_equity * (1.0 + risk_fraction * net_atr / 1.5)
            peak = max(peak, marked_equity)
            maximum_drawdown = max(maximum_drawdown, (peak - marked_equity) / peak)
            marks += 1
        equity = marked_equity
    elapsed_years = (
        (trades.release_time.max() - trades.decision_time.min()).total_seconds()
        / (365.25 * 24.0 * 3600.0)
    )
    leverage = risk_fraction * trades.entry_price / (1.5 * trades.barrier_atr_h3)
    return {
        "trades": len(trades),
        "risk_fraction_per_trade": risk_fraction,
        "terminal_equity_multiple": equity,
        "total_return": equity - 1.0,
        "annualized_return": float(equity ** (1.0 / elapsed_years) - 1.0),
        "maximum_mark_to_market_drawdown": maximum_drawdown,
        "return_over_maximum_drawdown": (
            float((equity ** (1.0 / elapsed_years) - 1.0) / maximum_drawdown)
            if maximum_drawdown
            else None
        ),
        "m15_marks": marks,
        "median_entry_leverage": float(leverage.median()),
        "p95_entry_leverage": float(leverage.quantile(0.95)),
        "maximum_entry_leverage": float(leverage.max()),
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
    trades = select_with_concurrency_cap(all_trades, 1)

    cases = {}
    for cost in COST_CASES:
        cases[cost["name"]] = {
            "assumptions": cost,
            "risk_levels": {
                f"{risk_fraction * 100:.2f}_percent": _equity_curve(
                    trades,
                    bid,
                    ask,
                    positions,
                    risk_fraction,
                    float(cost["slippage_pips_per_side"]),
                    (
                        float(cost["financing_pips_per_day"])
                        if cost["financing_pips_per_day"] is not None
                        else None
                    ),
                    cost.get("annual_rates"),
                    float(cost.get("conversion_price", OBSERVED_MID)),
                )
                for risk_fraction in RISK_FRACTIONS
            },
        }
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": "one EUR/USD position; uncapped horizon/profit; -1.5 ATR stop; RSI 60 at +0.5 ATR rungs",
        "position_sizing": "fixed fraction of entry equity at risk at the -1.5 ATR stop",
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "accepted_trades": len(trades)},
        "cost_cases": cases,
        "limitations": [
            "Mark-to-market uses M15 executable closes and cannot observe intrabar drawdown before non-stop exits.",
            "Current side-specific OANDA rates are a forward stress, not a historical-rate reconstruction.",
            "Compounding assumes fills at modeled prices and sufficient margin at every entry.",
            "The recent period is not a pristine holdout.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for case, content in cases.items():
        result = content["risk_levels"]["0.50_percent"]
        print(
            f"{case} at 0.50% risk: CAGR={result['annualized_return']:.2%} "
            f"MTM DD={result['maximum_mark_to_market_drawdown']:.2%} "
            f"terminal={result['terminal_equity_multiple']:.3f}x"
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
