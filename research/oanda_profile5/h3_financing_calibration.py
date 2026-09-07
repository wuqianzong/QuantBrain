"""Calibrate the uncapped H3 portfolio to current side-specific OANDA financing.

The account instrument endpoint exposes current annual financing rates, not a
historical rate series.  This study therefore treats the observed rates as a
forward-looking cost stress and uses the normal three-day Wednesday rollover.
It must not be interpreted as an exact reconstruction of historical swaps.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_portfolio_cost_validation import (
    DEFAULT_DATASET,
    DEFAULT_SOURCE,
    EURUSD_PIP,
    _attach_trade_times,
    _metrics_for_column,
    _year_block_bootstrap,
    _yearly_metrics,
    select_with_concurrency_cap,
)
from research.oanda_profile5.h3_rsi_exit import RSI_PERIOD
from research.oanda_profile5.h3_rsi_unlimited_horizon import _run
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/financing_calibration.json"
)
OBSERVED_AT = "2026-09-07"
OBSERVED_MID = (1.16132 + 1.16144) / 2.0
CURRENT_ANNUAL_RATES = {"BUY": -0.0219, "SELL": 0.0067}
NORMAL_FINANCING_DAYS = {
    "MONDAY": 1,
    "TUESDAY": 1,
    "WEDNESDAY": 3,
    "THURSDAY": 1,
    "FRIDAY": 1,
    "SATURDAY": 0,
    "SUNDAY": 0,
}
ROLLOVER_TIMEZONE = "America/New_York"
ROLLOVER_HOUR = 17


def annual_rate_to_pips_per_financing_day(
    annual_rate: float,
    conversion_price: float,
    pip_size: float = EURUSD_PIP,
) -> float:
    """Return signed quote-price pips for one financing day.

    OANDA expresses the rate against instrument base units.  Multiplying by
    EUR/USD converts the base-currency financing to quote-currency P&L, which
    can then be represented as a price move in pips.
    """

    return annual_rate * conversion_price / (365.0 * pip_size)


def financing_days_held(
    entry_time: pd.Timestamp,
    release_time: pd.Timestamp,
    schedule: Mapping[str, int] = NORMAL_FINANCING_DAYS,
) -> int:
    """Count scheduled financing days while a trade is open at 17:00 New York."""

    entry = pd.Timestamp(entry_time)
    release = pd.Timestamp(release_time)
    if entry.tzinfo is None or release.tzinfo is None:
        raise ValueError("entry_time and release_time must be timezone-aware")
    if release <= entry:
        raise ValueError("release_time must be later than entry_time")

    entry_local = entry.tz_convert(ROLLOVER_TIMEZONE)
    release_local = release.tz_convert(ROLLOVER_TIMEZONE)
    dates = pd.date_range(
        entry_local.date(), release_local.date(), freq="D", inclusive="both"
    )
    charged = 0
    for date in dates:
        rollover = pd.Timestamp(
            year=date.year,
            month=date.month,
            day=date.day,
            hour=ROLLOVER_HOUR,
            tz=ROLLOVER_TIMEZONE,
        )
        if entry_local < rollover < release_local:
            charged += int(schedule[rollover.day_name().upper()])
    return charged


def financing_adjusted_pnl(
    trades: pd.DataFrame,
    rates: Mapping[str, float] = CURRENT_ANNUAL_RATES,
    conversion_price: float = OBSERVED_MID,
    slippage_pips_per_side: float = 0.10,
    pip_size: float = EURUSD_PIP,
) -> pd.Series:
    financing_days = pd.Series(
        [
            financing_days_held(entry, release)
            for entry, release in zip(trades.decision_time, trades.release_time)
        ],
        index=trades.index,
        dtype=float,
    )
    signed_pips_per_day = trades.side.map(
        {
            side: annual_rate_to_pips_per_financing_day(
                rate, conversion_price, pip_size
            )
            for side, rate in rates.items()
        }
    )
    if signed_pips_per_day.isna().any():
        raise ValueError("unsupported trade side in financing calculation")
    financing_pips = financing_days * signed_pips_per_day
    slippage_pips = 2.0 * slippage_pips_per_side
    adjustment_atr = (
        (financing_pips - slippage_pips) * pip_size / trades.barrier_atr_h3
    )
    return trades.pnl_atr + adjustment_atr


def _side_report(trades: pd.DataFrame, pnl_column: str) -> dict[str, Any]:
    return {
        side: {
            "trades": len(group),
            "metrics": _metrics_for_column(group, pnl_column),
            "mean_financing_days": float(group.financing_days.mean()),
            "maximum_financing_days": int(group.financing_days.max()),
        }
        for side, group in trades.groupby("side", sort=True)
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
    trades["financing_days"] = [
        financing_days_held(entry, release)
        for entry, release in zip(trades.decision_time, trades.release_time)
    ]
    trades["pnl_current_rate"] = financing_adjusted_pnl(trades)

    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": (
            "one EUR/USD position; uncapped horizon/profit; -1.5 ATR stop; "
            "RSI 60 at +0.5 ATR rungs"
        ),
        "dataset": {
            "path": str(dataset),
            "sha256": sha256(dataset),
            "accepted_trades": len(trades),
        },
        "oanda_rate_snapshot": {
            "observed_at": OBSERVED_AT,
            "environment": "practice",
            "instrument": "EUR_USD",
            "annual_rates": CURRENT_ANNUAL_RATES,
            "conversion_mid": OBSERVED_MID,
            "equivalent_pips_per_financing_day": {
                side: annual_rate_to_pips_per_financing_day(rate, OBSERVED_MID)
                for side, rate in CURRENT_ANNUAL_RATES.items()
            },
            "normal_week_schedule_used": NORMAL_FINANCING_DAYS,
            "observed_account_margin_rate": 0.05,
            "observed_account_currency": "SGD",
            "observed_account_hedging_enabled": False,
        },
        "execution_assumption": {"slippage_pips_per_side": 0.10},
        "all": _metrics_for_column(trades, "pnl_current_rate"),
        "development_2015_2020": _metrics_for_column(
            trades[trades.year <= 2020], "pnl_current_rate"
        ),
        "recent_2021_2026": _metrics_for_column(
            trades[trades.year >= 2021], "pnl_current_rate"
        ),
        "yearly": _yearly_metrics(trades, "pnl_current_rate"),
        "by_side": _side_report(trades, "pnl_current_rate"),
        "year_block_bootstrap": _year_block_bootstrap(trades, "pnl_current_rate"),
        "financing_exposure": {
            "trades_crossing_rollover": int((trades.financing_days > 0).sum()),
            "total_financing_days": int(trades.financing_days.sum()),
            "maximum_financing_days": int(trades.financing_days.max()),
        },
        "limitations": [
            "Current 2026 rates are applied to the full history as a forward cost stress; historical OANDA rates were not available.",
            "The normal Wednesday three-day rollover is used; historical holiday adjustments are unavailable.",
            "Financing conversion uses the current EUR/USD midpoint rather than each historical rollover price.",
            "The recent period has already been inspected and is not a pristine holdout.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"current-rate financing: full PF={report['all']['profit_factor']:.3f} "
        f"net={report['all']['net_atr_units']:.1f}; "
        f"recent PF={report['recent_2021_2026']['profit_factor']:.3f} "
        f"net={report['recent_2021_2026']['net_atr_units']:.1f}"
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
