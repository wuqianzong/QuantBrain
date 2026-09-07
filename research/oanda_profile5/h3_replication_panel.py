"""Evaluate the frozen H3 rule on every preregistered replication instrument."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_portfolio_cost_validation import (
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


DEFAULT_SPEC = Path("research/oanda_profile5/h3_replication_panel_spec.json")
DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/replication_panel.json"
)
SLIPPAGE_PIPS_PER_SIDE = 0.10
PANEL = {
    "GBP_USD": {
        "source": Path("artifacts/oanda_profile5_gbpusd"),
        "dataset": Path("artifacts/oanda_profile5_h3_gbpusd/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.0001,
    },
    "AUD_USD": {
        "source": Path("artifacts/oanda_profile5_audusd"),
        "dataset": Path("artifacts/oanda_profile5_h3_audusd/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.0001,
    },
    "NZD_USD": {
        "source": Path("artifacts/oanda_profile5_nzdusd"),
        "dataset": Path("artifacts/oanda_profile5_h3_nzdusd/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.0001,
    },
    "USD_CAD": {
        "source": Path("artifacts/oanda_profile5_usdcad"),
        "dataset": Path("artifacts/oanda_profile5_h3_usdcad/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.0001,
    },
    "USD_CHF": {
        "source": Path("artifacts/oanda_profile5_usdchf"),
        "dataset": Path("artifacts/oanda_profile5_h3_usdchf/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.0001,
    },
}


def slippage_adjusted_pnl(
    pnl_atr: pd.Series,
    entry_atr: pd.Series,
    pip_size: float,
    slippage_pips_per_side: float = SLIPPAGE_PIPS_PER_SIDE,
) -> pd.Series:
    if pip_size <= 0 or slippage_pips_per_side < 0:
        raise ValueError("pip size must be positive and slippage cannot be negative")
    return pnl_atr - 2.0 * slippage_pips_per_side * pip_size / entry_atr


def load_instrument(
    instrument: str,
    source: Path,
    dataset: Path,
    pip_size: float,
    concurrency_cap: int | None = 1,
) -> pd.DataFrame:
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
    trades = _attach_trade_times(candidates, results, common)
    if concurrency_cap is not None:
        trades = select_with_concurrency_cap(trades, concurrency_cap)
    trades = trades[trades.exit_type != "CENSORED"].copy()
    trades["instrument"] = instrument
    trades["pnl_panel_atr"] = slippage_adjusted_pnl(
        trades.pnl_atr,
        trades.barrier_atr_h3,
        pip_size,
    )
    trades.attrs["dataset"] = str(dataset)
    trades.attrs["dataset_sha256"] = sha256(dataset)
    return trades


def _periods(trades: pd.DataFrame) -> dict[str, Any]:
    return {
        "all_2015_2026": _metrics_for_column(trades, "pnl_panel_atr"),
        "development_2015_2020": _metrics_for_column(
            trades[trades.year <= 2020], "pnl_panel_atr"
        ),
        "recent_2021_2026": _metrics_for_column(
            trades[trades.year >= 2021], "pnl_panel_atr"
        ),
        "yearly": _yearly_metrics(trades, "pnl_panel_atr"),
    }


def _passes_instrument(periods: Mapping[str, Any], minimum_trades: int) -> bool:
    full = periods["all_2015_2026"]
    recent = periods["recent_2021_2026"]
    return bool(
        full["trades"] >= minimum_trades
        and full["profit_factor"] > 1.0
        and recent["profit_factor"] > 1.0
    )


def analyze(spec_path: Path, report_path: Path) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if spec["instruments"] != list(PANEL):
        raise ValueError("panel implementation does not match frozen instrument order")
    minimum_trades = int(spec["evaluation"]["minimum_instrument_trades"])
    by_instrument = {
        instrument: load_instrument(
            instrument,
            Path(config["source"]),
            Path(config["dataset"]),
            float(config["pip_size"]),
        )
        for instrument, config in PANEL.items()
    }
    instrument_reports = {}
    for instrument, trades in by_instrument.items():
        periods = _periods(trades)
        instrument_reports[instrument] = {
            "dataset": trades.attrs["dataset"],
            "dataset_sha256": trades.attrs["dataset_sha256"],
            "periods": periods,
            "passes_instrument_rule": _passes_instrument(periods, minimum_trades),
        }
    combined = pd.concat(by_instrument.values(), ignore_index=True).sort_values(
        ["release_time", "decision_time"]
    )
    combined_periods = _periods(combined)
    passing = sum(
        int(item["passes_instrument_rule"])
        for item in instrument_reports.values()
    )
    combined_full = combined_periods["all_2015_2026"]
    combined_recent = combined_periods["recent_2021_2026"]
    panel_passed = bool(
        passing >= 3
        and combined_full["profit_factor"] >= 1.05
        and combined_recent["profit_factor"] >= 1.05
    )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "FAILED" if not panel_passed else "PASSED",
        "frozen_spec": {"path": str(spec_path), "sha256": sha256(spec_path)},
        "cost_model": {
            "spread": "embedded OANDA bid/ask candles",
            "slippage_pips_per_side": SLIPPAGE_PIPS_PER_SIDE,
            "financing": "excluded; omission is favorable for this falsification test",
        },
        "instruments": instrument_reports,
        "combined_equal_trade_pool": combined_periods,
        "annual_block_bootstrap": _year_block_bootstrap(
            combined, "pnl_panel_atr"
        ),
        "predeclared_decision": {
            "passing_instruments_required": 3,
            "passing_instruments_observed": passing,
            "combined_full_pf_required": 1.05,
            "combined_recent_pf_required": 1.05,
            "panel_passed": panel_passed,
            "interpretation": (
                "The unchanged rule does not generalize across the preregistered "
                "major-FX panel; do not broaden deployment or treat the selected "
                "EUR_USD/USD_JPY result as production proof."
                if not panel_passed
                else "The historical panel criterion passed; forward validation remains required."
            ),
        },
        "limitations": [
            "The panel became inspected when this report was generated and cannot be reused as an untouched holdout.",
            "Financing is omitted because historical rates are unavailable; adding ordinary adverse financing cannot rescue a losing gross-after-slippage result.",
            "Cross-instrument dependence means the combined trade pool is not an independent sample of every trade.",
            "Failure diagnoses non-generalization but does not by itself identify the causal missing regime variable.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"panel={report['status']} passing={passing}/5 "
        f"full PF={combined_full['profit_factor']:.3f} "
        f"recent PF={combined_recent['profit_factor']:.3f}"
    )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", default=str(DEFAULT_SPEC))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    analyze(Path(args.spec), Path(args.report))


if __name__ == "__main__":
    main()
