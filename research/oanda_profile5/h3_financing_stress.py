"""Stress the frozen H3 portfolio against adverse OANDA financing regimes."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from research.oanda_profile5.h3_financing_calibration import financing_adjusted_pnl
from research.oanda_profile5.h3_portfolio_cost_validation import (
    _metrics_for_column,
    _year_block_bootstrap,
)
from research.oanda_profile5.h3_two_instrument_portfolio import (
    INSTRUMENTS,
    _load_costed_trades,
)
from research.oanda_profile5.pipeline import rfc3339


DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/financing_stress.json"
)
DEFAULT_SHADOW_STATE = Path("logs/oanda_h3_shadow_state.json")
SLIPPAGE_PIPS_PER_SIDE = 0.10
MINIMUM_ACCEPTABLE_PF = 1.05
FLAT_ADVERSE_RATES = (0.00, 0.01, 0.02, 0.03, 0.05, 0.10)


def adverse_rates(annual_charge: float) -> dict[str, float]:
    """Return an annual charge applied to both long and short positions."""

    if annual_charge < 0:
        raise ValueError("annual_charge cannot be negative")
    return {"BUY": -float(annual_charge), "SELL": -float(annual_charge)}


def observed_adverse_rates(rates: Mapping[str, float]) -> dict[str, float]:
    """Remove favorable carry while retaining each side's observed magnitude."""

    return {side: -abs(float(rate)) for side, rate in rates.items()}


def load_observed_rates(
    state_path: Path,
) -> tuple[dict[str, dict[str, float]], dict[str, Any]]:
    """Use the collector's newest daily OANDA snapshot when it is available."""

    fallback = {
        instrument: dict(config["annual_rates"])
        for instrument, config in INSTRUMENTS.items()
    }
    if not state_path.exists():
        return fallback, {
            "kind": "frozen_research_configuration",
            "state_path": str(state_path),
            "observed_at": None,
        }
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    snapshots = payload.get("financing_snapshots", [])
    if not snapshots:
        return fallback, {
            "kind": "frozen_research_configuration",
            "state_path": str(state_path),
            "observed_at": None,
        }
    latest = snapshots[-1]
    metadata = latest.get("instruments", {})
    rates: dict[str, dict[str, float]] = {}
    for instrument in INSTRUMENTS:
        item = metadata.get(instrument)
        if not isinstance(item, Mapping):
            raise ValueError(f"latest financing snapshot is missing {instrument}")
        rates[instrument] = {
            "BUY": float(item["long_rate"]),
            "SELL": float(item["short_rate"]),
        }
    return rates, {
        "kind": "shadow_collector_daily_snapshot",
        "state_path": str(state_path),
        "observed_at": latest.get("observed_at"),
        "observed_date_utc": latest.get("observed_date_utc"),
    }


def _apply_rates(
    trades_by_instrument: Mapping[str, pd.DataFrame],
    rates_by_instrument: Mapping[str, Mapping[str, float]],
) -> pd.DataFrame:
    frames = []
    for instrument, trades in trades_by_instrument.items():
        config = INSTRUMENTS[instrument]
        frame = trades.copy()
        frame["pnl_stressed_atr"] = financing_adjusted_pnl(
            frame,
            rates=rates_by_instrument[instrument],
            conversion_price=float(config["conversion_mid"]),
            slippage_pips_per_side=SLIPPAGE_PIPS_PER_SIDE,
            pip_size=float(config["pip_size"]),
        )
        frames.append(frame)
    return pd.concat(frames, ignore_index=True).sort_values(
        ["release_time", "decision_time"]
    )


def _scenario_report(trades: pd.DataFrame) -> dict[str, Any]:
    full = _metrics_for_column(trades, "pnl_stressed_atr")
    recent = _metrics_for_column(
        trades[trades.year >= 2021], "pnl_stressed_atr"
    )
    return {
        "all_2015_2026": full,
        "recent_2021_2026": recent,
        "passes_full_pf_1_05": full["profit_factor"] >= MINIMUM_ACCEPTABLE_PF,
        "passes_recent_pf_1_05": recent["profit_factor"] >= MINIMUM_ACCEPTABLE_PF,
    }


def _flat_rate_result(
    trades_by_instrument: Mapping[str, pd.DataFrame], annual_charge: float
) -> pd.DataFrame:
    rates = {
        instrument: adverse_rates(annual_charge)
        for instrument in trades_by_instrument
    }
    return _apply_rates(trades_by_instrument, rates)


def _maximum_flat_charge(
    trades_by_instrument: Mapping[str, pd.DataFrame],
    metric: str,
    threshold: float,
    lower: float = 0.0,
    upper: float = 0.20,
    iterations: int = 40,
) -> float:
    """Solve the largest symmetric adverse annual rate meeting a metric floor."""

    for _ in range(iterations):
        midpoint = (lower + upper) / 2.0
        trades = _flat_rate_result(trades_by_instrument, midpoint)
        if metric == "profit_factor":
            value = _metrics_for_column(trades, "pnl_stressed_atr")[metric]
        elif metric == "net_atr_units":
            value = _metrics_for_column(trades, "pnl_stressed_atr")[metric]
        else:
            raise ValueError(f"unsupported break-even metric: {metric}")
        if value >= threshold:
            lower = midpoint
        else:
            upper = midpoint
    return lower


def analyze(report_path: Path, state_path: Path = DEFAULT_SHADOW_STATE) -> dict[str, Any]:
    trades_by_instrument = {
        instrument: _load_costed_trades(instrument, config)
        for instrument, config in INSTRUMENTS.items()
    }

    observed_rates, observed_rate_source = load_observed_rates(state_path)
    observed_adverse = {
        instrument: observed_adverse_rates(config["annual_rates"])
        for instrument, config in INSTRUMENTS.items()
    }

    scenarios: dict[str, Any] = {
        "observed_2026_09_07": _scenario_report(
            _apply_rates(trades_by_instrument, observed_rates)
        ),
        "observed_magnitudes_all_adverse": _scenario_report(
            _apply_rates(trades_by_instrument, observed_adverse)
        ),
    }
    for rate in FLAT_ADVERSE_RATES:
        scenarios[f"flat_{rate * 100:.0f}pct_annual_charge"] = _scenario_report(
            _flat_rate_result(trades_by_instrument, rate)
        )

    pf_floor_rate = _maximum_flat_charge(
        trades_by_instrument, "profit_factor", MINIMUM_ACCEPTABLE_PF
    )
    net_break_even_rate = _maximum_flat_charge(
        trades_by_instrument, "net_atr_units", 0.0
    )
    stressed_for_bootstrap = _flat_rate_result(trades_by_instrument, pf_floor_rate)

    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": (
            "frozen EUR_USD plus USD_JPY H3 portfolio; uncapped holding and "
            "profit; -1.5 ATR stop; constant RSI 60 exit at +0.5 ATR rungs"
        ),
        "method": {
            "spread": "embedded historical OANDA bid/ask",
            "slippage_pips_per_side": SLIPPAGE_PIPS_PER_SIDE,
            "financing": (
                "base units multiplied by annual side rate / 365 and converted "
                "through instrument price; standardized seven financing days "
                "per week with the normal three-day Wednesday rollover"
            ),
            "flat_adverse_definition": (
                "the same negative annual rate is charged to every long and "
                "short position in both instruments"
            ),
        },
        "trade_counts": {
            instrument: len(trades)
            for instrument, trades in trades_by_instrument.items()
        },
        "observed_rates": observed_rates,
        "observed_rate_source": observed_rate_source,
        "scenarios": scenarios,
        "cost_capacity": {
            "maximum_flat_annual_charge_for_pf_1_05": pf_floor_rate,
            "flat_annual_charge_at_net_break_even": net_break_even_rate,
            "annual_block_bootstrap_at_pf_floor": _year_block_bootstrap(
                stressed_for_bootstrap, "pnl_stressed_atr"
            ),
        },
        "production_guardrail": {
            "decision": "DO_NOT_USE_A_STATIC_FINANCING_ASSUMPTION",
            "requirements": [
                "Capture OANDA side-specific rates and rollover schedule daily.",
                "Include accrued financing in every shadow/practice performance gate.",
                "Pause new entries if a current-rate historical replay falls below PF 1.05.",
                "Do not close an existing protected position solely because rates change without a separately validated exit rule.",
            ],
        },
        "limitations": [
            "Historical OANDA financing rates are not reconstructed.",
            "Financing conversion prices remain the frozen 2026 research "
            "midpoints; only the annual side rates refresh from shadow state.",
            "A flat adverse rate is a sensitivity test, not a forecast.",
            "Historical holiday rollover reallocations are unavailable; the "
            "standard Monday/Tuesday/Thursday/Friday one-day and Wednesday "
            "three-day schedule is used.",
            "The historical datasets have already been inspected and are not untouched holdouts.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"PF 1.05 flat adverse-rate capacity={pf_floor_rate:.3%}; "
        f"net break-even={net_break_even_rate:.3%}"
    )
    for name, scenario in scenarios.items():
        full = scenario["all_2015_2026"]
        recent = scenario["recent_2021_2026"]
        print(
            f"{name}: full PF={full['profit_factor']:.3f} "
            f"net={full['net_atr_units']:.1f}; "
            f"recent PF={recent['profit_factor']:.3f} "
            f"net={recent['net_atr_units']:.1f}"
        )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--state", default=str(DEFAULT_SHADOW_STATE))
    args = parser.parse_args()
    analyze(Path(args.report), Path(args.state))


if __name__ == "__main__":
    main()
