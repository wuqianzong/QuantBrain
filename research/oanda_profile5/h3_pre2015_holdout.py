"""Evaluate the frozen H3 strategy on the preregistered 2005-2014 holdout."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from research.oanda_profile5.h3_financing_calibration import financing_days_held
from research.oanda_profile5.h3_portfolio_cost_validation import (
    _metrics_for_column,
    _year_block_bootstrap,
    _yearly_metrics,
)
from research.oanda_profile5.h3_replication_panel import load_instrument
from research.oanda_profile5.pipeline import rfc3339, sha256


DEFAULT_SPEC = Path("research/oanda_profile5/h3_pre2015_holdout_spec.json")
DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/pre2015_holdout.json"
)
ADVERSE_ANNUAL_RATE = -0.02
INSTRUMENTS = {
    "EUR_USD": {
        "source": Path("artifacts/oanda_profile5_pre2015_eurusd"),
        "dataset": Path("artifacts/oanda_profile5_h3_pre2015_eurusd/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.0001,
    },
    "USD_JPY": {
        "source": Path("artifacts/oanda_profile5_pre2015_usdjpy"),
        "dataset": Path("artifacts/oanda_profile5_h3_pre2015_usdjpy/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.01,
    },
}


def adverse_financing_adjustment_atr(
    financing_days: pd.Series,
    entry_price: pd.Series,
    entry_atr: pd.Series,
    annual_rate: float = ADVERSE_ANNUAL_RATE,
) -> pd.Series:
    if annual_rate > 0:
        raise ValueError("holdout financing rate must be a charge, not a credit")
    if (entry_price <= 0).any() or (entry_atr <= 0).any():
        raise ValueError("entry price and ATR must be positive")
    return financing_days * annual_rate * entry_price / (365.0 * entry_atr)


def _load(instrument: str, config: dict[str, Any]) -> pd.DataFrame:
    trades = load_instrument(
        instrument,
        Path(config["source"]),
        Path(config["dataset"]),
        float(config["pip_size"]),
    )
    trades["financing_days"] = [
        financing_days_held(entry, release)
        for entry, release in zip(trades.decision_time, trades.release_time)
    ]
    trades["pnl_holdout_atr"] = trades.pnl_panel_atr + adverse_financing_adjustment_atr(
        trades.financing_days,
        trades.entry_price,
        trades.barrier_atr_h3,
    )
    return trades


def _periods(trades: pd.DataFrame) -> dict[str, Any]:
    return {
        "all": _metrics_for_column(trades, "pnl_holdout_atr"),
        "yearly": _yearly_metrics(trades, "pnl_holdout_atr"),
        "positive_calendar_years": int(
            sum(
                value["net_atr_units"] > 0
                for value in _yearly_metrics(trades, "pnl_holdout_atr").values()
            )
        ),
    }


def analyze(spec_path: Path, report_path: Path) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if spec["instruments"] != list(INSTRUMENTS):
        raise ValueError("holdout implementation does not match frozen instruments")
    if float(spec["cost_model"]["slippage_pips_per_side"]) != 0.10:
        raise ValueError("holdout slippage does not match implementation")
    by_instrument = {
        instrument: _load(instrument, config)
        for instrument, config in INSTRUMENTS.items()
    }
    combined = pd.concat(by_instrument.values(), ignore_index=True).sort_values(
        ["release_time", "decision_time"]
    )
    instrument_reports = {
        instrument: {
            "dataset": str(INSTRUMENTS[instrument]["dataset"]),
            "dataset_sha256": sha256(Path(INSTRUMENTS[instrument]["dataset"])),
            **_periods(trades),
        }
        for instrument, trades in by_instrument.items()
    }
    combined_periods = _periods(combined)
    requirements = spec["success_rule"]
    checks = {
        "combined_trade_count": combined_periods["all"]["trades"]
        >= int(requirements["minimum_combined_trades"]),
        "each_instrument_pf": all(
            result["all"]["profit_factor"]
            >= float(requirements["minimum_each_instrument_profit_factor"])
            for result in instrument_reports.values()
        ),
        "combined_pf": combined_periods["all"]["profit_factor"]
        >= float(requirements["minimum_combined_profit_factor"]),
        "positive_years": combined_periods["positive_calendar_years"]
        >= int(requirements["minimum_positive_calendar_years"]),
    }
    bootstrap = _year_block_bootstrap(combined, "pnl_holdout_atr")
    checks["annual_bootstrap_lower_positive"] = (
        bootstrap["annual_net_atr_95pct_bootstrap_interval"][0]
        > float(requirements["annual_block_bootstrap_95pct_lower_mean_atr_above"])
    )
    passed = all(checks.values())
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "PASSED" if passed else "FAILED",
        "frozen_spec": {"path": str(spec_path), "sha256": sha256(spec_path)},
        "period": spec["history"],
        "cost_model": spec["cost_model"],
        "instruments": instrument_reports,
        "combined": combined_periods,
        "annual_block_bootstrap": bootstrap,
        "success_checks": checks,
        "decision": (
            "The untouched earlier period corroborates the selected two-pair hypothesis; forward validation remains mandatory."
            if passed
            else "The selected two-pair hypothesis failed its preregistered untouched earlier-period test and is not eligible for production development."
        ),
        "limitations": [
            "This is reverse-time validation and does not replace live forward evidence.",
            "A constant adverse financing rate is a stress, not historical swap reconstruction.",
            "Entry price approximates the base-to-quote conversion at each rollover.",
            "M15 candles cannot measure non-stop intrabar exit slippage beyond the fixed allowance.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"pre-2015 holdout={report['status']} trades={combined_periods['all']['trades']} "
        f"PF={combined_periods['all']['profit_factor']:.3f} "
        f"net={combined_periods['all']['net_atr_units']:.1f} "
        f"positive_years={combined_periods['positive_calendar_years']}/10"
    )
    for instrument, result in instrument_reports.items():
        print(
            f"{instrument}: trades={result['all']['trades']} "
            f"PF={result['all']['profit_factor']:.3f} "
            f"net={result['all']['net_atr_units']:.1f}"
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
