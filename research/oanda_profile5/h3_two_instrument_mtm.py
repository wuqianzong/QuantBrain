"""Synchronize mark-to-market risk for the frozen two-instrument H3 portfolio."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from research.oanda_profile5.h3_financing_calibration import (
    NORMAL_FINANCING_DAYS,
    ROLLOVER_TIMEZONE,
)
from research.oanda_profile5.h3_portfolio_equity_validation import marked_pnl_atr
from research.oanda_profile5.h3_two_instrument_portfolio import (
    DEFAULT_REPORT as REALIZED_REPORT,
    INSTRUMENTS,
    RISK_FRACTIONS,
    _load_costed_trades,
)
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/two_instrument_mtm.json"
)


@dataclass
class _OpenTrade:
    trade: Any
    size_per_atr: float
    start_position: int
    financing_days: int = 0
    current_contribution: float = 0.0


def _market(source: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict[pd.Timestamp, int]]:
    bid = _frame(source / "raw" / "m15_bid.csv.gz")
    ask = _frame(source / "raw" / "m15_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    return bid, ask, {timestamp: index for index, timestamp in enumerate(common)}


def simulate_synchronized_mtm(
    trades_by_instrument: Mapping[str, pd.DataFrame],
    markets: Mapping[
        str, tuple[pd.DataFrame, pd.DataFrame, dict[pd.Timestamp, int]]
    ],
    cost_config: Mapping[str, Mapping[str, Any]],
    risk_fraction_per_position: float,
) -> dict[str, Any]:
    if risk_fraction_per_position <= 0:
        raise ValueError("risk_fraction_per_position must be positive")
    entries: dict[pd.Timestamp, list[tuple[str, Any]]] = {}
    for instrument, frame in trades_by_instrument.items():
        for trade in frame.itertuples(index=False):
            entries.setdefault(trade.decision_time, []).append((instrument, trade))

    first = min(entries)
    last_release = max(
        frame.release_time.max() for frame in trades_by_instrument.values()
    )
    timeline = sorted(
        set().union(
            *[
                set(bid.loc[(bid.index >= first) & (bid.index < last_release)].index)
                for bid, _, _ in markets.values()
            ]
        )
    )
    balance = 1.0
    equity = 1.0
    peak = 1.0
    maximum_drawdown = 0.0
    maximum_positions = 0
    active: dict[str, _OpenTrade] = {}
    marks = 0

    for timestamp in timeline:
        entry_equity = equity
        for instrument, trade in entries.get(timestamp, []):
            if instrument in active:
                raise RuntimeError(f"overlapping {instrument} trades violate the one-position policy")
            positions = markets[instrument][2]
            active[instrument] = _OpenTrade(
                trade=trade,
                size_per_atr=entry_equity * risk_fraction_per_position / 1.5,
                start_position=positions[timestamp],
            )
        maximum_positions = max(maximum_positions, len(active))

        completed: list[str] = []
        for instrument, position in active.items():
            bid, ask, positions = markets[instrument]
            market_position = positions.get(timestamp)
            if market_position is None or market_position < position.start_position:
                continue
            offset = market_position - position.start_position
            if offset >= int(position.trade.exit_m15_bar):
                continue
            local = timestamp.tz_convert(ROLLOVER_TIMEZONE)
            if (
                local.hour == 17
                and local.minute == 0
                and timestamp > position.trade.decision_time
            ):
                position.financing_days += NORMAL_FINANCING_DAYS[
                    local.day_name().upper()
                ]
            config = cost_config[instrument]
            net_atr = marked_pnl_atr(
                position.trade,
                offset,
                bid.iloc[market_position],
                ask.iloc[market_position],
                float(config["slippage_pips_per_side"]),
                None,
                dict(config["annual_rates"]),
                float(config["conversion_mid"]),
                position.financing_days,
                float(config["pip_size"]),
            )
            position.current_contribution = position.size_per_atr * net_atr
            if timestamp + pd.Timedelta(minutes=15) == position.trade.release_time:
                completed.append(instrument)

        equity = balance + sum(item.current_contribution for item in active.values())
        peak = max(peak, equity)
        maximum_drawdown = max(maximum_drawdown, (peak - equity) / peak)
        marks += 1
        for instrument in completed:
            balance += active[instrument].current_contribution
            del active[instrument]
        equity = balance + sum(item.current_contribution for item in active.values())

    if active:
        raise RuntimeError("resolved portfolio ended with open simulated trades")
    elapsed_years = (last_release - first).total_seconds() / (365.25 * 24.0 * 3600.0)
    annualized_return = float(balance ** (1.0 / elapsed_years) - 1.0)
    return {
        "risk_fraction_per_position": risk_fraction_per_position,
        "maximum_nominal_stop_risk": risk_fraction_per_position * maximum_positions,
        "terminal_equity_multiple": balance,
        "annualized_return": annualized_return,
        "maximum_synchronized_mark_to_market_drawdown": maximum_drawdown,
        "return_over_drawdown": (
            annualized_return / maximum_drawdown if maximum_drawdown else None
        ),
        "maximum_simultaneous_positions": maximum_positions,
        "m15_timeline_marks": marks,
    }


def analyze(report_path: Path) -> dict[str, Any]:
    trades = {
        instrument: _load_costed_trades(instrument, config)
        for instrument, config in INSTRUMENTS.items()
    }
    markets = {
        instrument: _market(Path(config["source"]))
        for instrument, config in INSTRUMENTS.items()
    }
    risk_results = {
        f"{risk * 100:.3f}_percent_per_position": simulate_synchronized_mtm(
            trades, markets, INSTRUMENTS, risk
        )
        for risk in RISK_FRACTIONS
    }
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy": (
            "frozen uncapped H3/RSI; one position each in EUR_USD and USD_JPY"
        ),
        "cost_model": (
            "embedded bid/ask plus 0.10 pip slippage per side and current "
            "side-specific OANDA financing with normal New York rollover"
        ),
        "risk_levels": risk_results,
        "source_realized_report": {
            "path": str(REALIZED_REPORT),
            "sha256": sha256(REALIZED_REPORT),
        },
        "limitations": [
            "M15 closes cannot observe intrabar drawdown except that stop exits are fixed at the protective stop plus modeled costs.",
            "Current financing rates are a forward stress rather than historical swap reconstruction.",
            "Simultaneous entries size from the same pre-entry portfolio equity.",
            "The historical and recent datasets have already been inspected; forward shadow evidence is still required.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, result in risk_results.items():
        print(
            f"{name}: CAGR={result['annualized_return']:.2%} "
            f"MTM DD={result['maximum_synchronized_mark_to_market_drawdown']:.2%} "
            f"terminal={result['terminal_equity_multiple']:.3f}x"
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
