"""Validate a frozen EUR/USD plus USD/JPY uncapped H3 portfolio."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_financing_calibration import (
    CURRENT_ANNUAL_RATES,
    OBSERVED_MID,
    financing_adjusted_pnl,
)
from research.oanda_profile5.h3_portfolio_cost_validation import (
    _attach_trade_times,
    _metrics_for_column,
    _year_block_bootstrap,
    select_with_concurrency_cap,
)
from research.oanda_profile5.h3_rsi_exit import RSI_PERIOD, _metrics
from research.oanda_profile5.h3_rsi_unlimited_horizon import _run
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/two_instrument_portfolio.json"
)
RISK_FRACTIONS = (0.00125, 0.0025, 0.005)
INSTRUMENTS = {
    "EUR_USD": {
        "source": Path("artifacts/oanda_profile5"),
        "dataset": Path(
            "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
        ),
        "annual_rates": CURRENT_ANNUAL_RATES,
        "conversion_mid": OBSERVED_MID,
        "pip_size": 0.0001,
        "slippage_pips_per_side": 0.10,
    },
    "USD_JPY": {
        "source": Path("artifacts/oanda_profile5_usdjpy"),
        "dataset": Path(
            "artifacts/oanda_profile5_h3_usdjpy/features/profile5_oanda_h3_candidates.csv.gz"
        ),
        "annual_rates": {"BUY": 0.0204, "SELL": -0.0356},
        "conversion_mid": (156.234 + 156.273) / 2.0,
        "pip_size": 0.01,
        "slippage_pips_per_side": 0.10,
    },
}


def _load_costed_trades(instrument: str, config: Mapping[str, Any]) -> pd.DataFrame:
    dataset = Path(config["dataset"])
    source = Path(config["source"])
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
    trades = select_with_concurrency_cap(all_trades, 1)
    trades["instrument"] = instrument
    trades["pnl_costed_atr"] = financing_adjusted_pnl(
        trades,
        rates=config["annual_rates"],
        conversion_price=float(config["conversion_mid"]),
        slippage_pips_per_side=float(config["slippage_pips_per_side"]),
        pip_size=float(config["pip_size"]),
    )
    return trades[trades.exit_type != "CENSORED"].copy()


def concurrency_summary(trades: pd.DataFrame) -> dict[str, Any]:
    events: list[tuple[pd.Timestamp, int]] = []
    for trade in trades.itertuples(index=False):
        events.append((trade.decision_time, 1))
        events.append((trade.release_time, -1))
    # Releases precede entries at an identical timestamp.
    events.sort(key=lambda item: (item[0], item[1]))
    active = 0
    maximum = 0
    hours_any = 0.0
    hours_two = 0.0
    previous: pd.Timestamp | None = None
    for timestamp, change in events:
        if previous is not None:
            hours = (timestamp - previous).total_seconds() / 3600.0
            if active >= 1:
                hours_any += hours
            if active >= 2:
                hours_two += hours
        active += change
        maximum = max(maximum, active)
        previous = timestamp
    return {
        "maximum_simultaneous_positions": maximum,
        "hours_with_any_position": hours_any,
        "hours_with_two_positions": hours_two,
        "two_position_share_of_invested_time": hours_two / hours_any if hours_any else 0.0,
    }


def compounded_realized_equity(
    trades: pd.DataFrame, risk_fraction_per_position: float
) -> dict[str, Any]:
    ordered = trades.sort_values(["release_time", "decision_time"])
    trade_returns = risk_fraction_per_position * ordered.pnl_costed_atr / 1.5
    equity = (1.0 + trade_returns).cumprod()
    peak = np.maximum.accumulate(np.insert(equity.to_numpy(), 0, 1.0))[1:]
    drawdown = (peak - equity.to_numpy()) / peak
    elapsed_years = (
        (ordered.release_time.max() - ordered.decision_time.min()).total_seconds()
        / (365.25 * 24.0 * 3600.0)
    )
    terminal = float(equity.iloc[-1])
    maximum_drawdown = float(drawdown.max())
    cagr = float(terminal ** (1.0 / elapsed_years) - 1.0)
    return {
        "risk_fraction_per_position": risk_fraction_per_position,
        "maximum_nominal_stop_risk_with_two_positions": 2.0 * risk_fraction_per_position,
        "terminal_equity_multiple": terminal,
        "annualized_return": cagr,
        "maximum_realized_drawdown": maximum_drawdown,
        "return_over_drawdown": cagr / maximum_drawdown if maximum_drawdown else None,
    }


def _monthly_correlation(trades: pd.DataFrame) -> float:
    frame = trades.copy()
    frame["month"] = frame.release_time.dt.tz_convert(None).dt.to_period("M")
    monthly = frame.pivot_table(
        index="month",
        columns="instrument",
        values="pnl_costed_atr",
        aggfunc="sum",
        fill_value=0.0,
    )
    return float(monthly.corr().iloc[0, 1])


def analyze(report_path: Path) -> dict[str, Any]:
    by_instrument = {
        instrument: _load_costed_trades(instrument, config)
        for instrument, config in INSTRUMENTS.items()
    }
    combined = pd.concat(by_instrument.values(), ignore_index=True)
    combined["pnl_atr"] = combined.pnl_costed_atr
    combined = combined.sort_values(["release_time", "decision_time"]).reset_index(drop=True)
    combined_metrics = {
        "all": _metrics(combined),
        "development_2015_2020": _metrics(combined[combined.year <= 2020]),
        "recent_2021_2026": _metrics(combined[combined.year >= 2021]),
        "yearly": {
            str(year): _metrics(group)
            for year, group in combined.groupby("year", sort=True)
        },
    }
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": (
            "frozen uncapped H3/RSI rule; maximum one position per instrument; "
            "EUR_USD plus USD_JPY"
        ),
        "cost_model": (
            "historical bid/ask spread plus 0.10 pip slippage per side and "
            "2026-09-07 side-specific OANDA financing applied as a forward stress"
        ),
        "instruments": {
            instrument: {
                "trades": len(trades),
                "metrics": _metrics_for_column(trades, "pnl_costed_atr"),
                "dataset": str(INSTRUMENTS[instrument]["dataset"]),
                "dataset_sha256": sha256(Path(INSTRUMENTS[instrument]["dataset"])),
            }
            for instrument, trades in by_instrument.items()
        },
        "combined": combined_metrics,
        "annual_block_bootstrap": _year_block_bootstrap(combined, "pnl_costed_atr"),
        "monthly_atr_pnl_correlation": _monthly_correlation(combined),
        "concurrency": concurrency_summary(combined),
        "realized_equity": {
            f"{risk * 100:.3f}_percent_per_position": compounded_realized_equity(
                combined, risk
            )
            for risk in RISK_FRACTIONS
        },
        "limitations": [
            "Current financing rates are applied to all history and are not historical swap reconstruction.",
            "Portfolio drawdown is based on realized exits; synchronized cross-instrument mark-to-market validation remains required.",
            "Equal ATR stop risk assumes correct SGD conversion and broker unit sizing at execution time.",
            "USD/JPY is an inspected replication set and cannot become a future untouched holdout.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    full = combined_metrics["all"]
    recent = combined_metrics["recent_2021_2026"]
    bootstrap = report["annual_block_bootstrap"]
    print(
        f"combined: trades={full['trades']} PF={full['profit_factor']:.3f} "
        f"net={full['net_atr_units']:.1f}; recent PF={recent['profit_factor']:.3f} "
        f"net={recent['net_atr_units']:.1f}; annual CI="
        f"{bootstrap['annual_net_atr_95pct_bootstrap_interval']}"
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
