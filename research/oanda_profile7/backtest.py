"""Cost-aware, orderless historical simulator for frozen Profile 7 v1."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, ema
from quantbrain.strategies.profile7 import (
    PROFILE7_SCHEMA,
    Profile7Config,
    initial_stop,
    profile7_signal_series,
    ratchet_trailing_stop,
)
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame, aggregate


SPEC = Path("research/oanda_profile7/profile7_spec.json")
REPORT = Path("artifacts/oanda_profile7/reports/baseline_v1.json")
TRADES = Path("artifacts/oanda_profile7/trades/baseline_v1.csv.gz")
SLIPPAGE_PIPS_PER_SIDE = 0.10
ADVERSE_FINANCING_RATE = -0.02
SOURCES = {
    "EUR_USD": (Path("artifacts/oanda_profile5"), 0.0001),
    "USD_JPY": (Path("artifacts/oanda_profile5_usdjpy"), 0.01),
    "GBP_USD": (Path("artifacts/oanda_profile5_gbpusd"), 0.0001),
    "AUD_USD": (Path("artifacts/oanda_profile5_audusd"), 0.0001),
    "NZD_USD": (Path("artifacts/oanda_profile5_nzdusd"), 0.0001),
    "USD_CAD": (Path("artifacts/oanda_profile5_usdcad"), 0.0001),
    "USD_CHF": (Path("artifacts/oanda_profile5_usdchf"), 0.0001),
}


def _load(root: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    bid = _frame(root / "raw" / "m15_bid.csv.gz")
    ask = _frame(root / "raw" / "m15_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    return bid.loc[common], ask.loc[common]


def simulate_instrument(
    instrument: str,
    root: Path,
    pip_size: float,
    config: Profile7Config | None = None,
    *,
    use_medium_exit: bool = True,
) -> pd.DataFrame:
    cfg = config or Profile7Config()
    m15_bid, m15_ask = _load(root)
    h4_bid, h4_ask = aggregate(m15_bid, 240), aggregate(m15_ask, 240)
    common_h4 = h4_bid.index.intersection(h4_ask.index)
    h4_bid, h4_ask = h4_bid.loc[common_h4], h4_ask.loc[common_h4]
    signals = profile7_signal_series(
        h4_bid.open.tolist(), h4_bid.high.tolist(), h4_bid.low.tolist(),
        h4_bid.close.tolist(), cfg,
    )
    medium = ema(h4_bid.close.tolist(), cfg.medium_ema_period)
    atr_values = atr(h4_bid.high.tolist(), h4_bid.low.tolist(), h4_bid.close.tolist(), cfg.atr_period)
    h4_position = {timestamp: index for index, timestamp in enumerate(common_h4)}
    m15_position = {timestamp: index for index, timestamp in enumerate(m15_bid.index)}
    slippage = SLIPPAGE_PIPS_PER_SIDE * pip_size
    unavailable_until: pd.Timestamp | None = None
    rows: list[dict[str, Any]] = []

    for signal_index, signal in enumerate(signals[:-1]):
        if signal is None:
            continue
        entry_time = common_h4[signal_index + 1]
        if unavailable_until is not None and entry_time <= unavailable_until:
            continue
        start = m15_position.get(entry_time)
        if start is None:
            continue
        is_buy = signal.side is OrderSide.BUY
        direction = 1.0 if is_buy else -1.0
        raw_entry = float(h4_ask.open.iloc[signal_index + 1] if is_buy else h4_bid.open.iloc[signal_index + 1])
        entry = raw_entry + direction * slippage
        stop = initial_stop(entry, signal.side, signal.atr, cfg.initial_stop_atr)
        favorable_extreme = entry
        deadline = entry_time + timedelta(days=cfg.maximum_holding_days)
        exit_time: pd.Timestamp | None = None
        exit_price: float | None = None
        exit_reason = "end_of_data"

        for m15_index in range(start, len(m15_bid)):
            timestamp = m15_bid.index[m15_index]
            bid_bar, ask_bar = m15_bid.iloc[m15_index], m15_ask.iloc[m15_index]
            boundary = h4_position.get(timestamp)
            if boundary is not None and boundary > signal_index + 1:
                completed = boundary - 1
                completed_atr = atr_values[completed]
                if completed_atr is not None:
                    if is_buy:
                        favorable_extreme = max(favorable_extreme, float(h4_bid.high.iloc[completed]))
                    else:
                        favorable_extreme = min(favorable_extreme, float(h4_ask.low.iloc[completed]))
                    stop = ratchet_trailing_stop(
                        stop, signal.side, favorable_extreme, float(completed_atr), cfg.trailing_stop_atr
                    )

            executable = bid_bar if is_buy else ask_bar
            stop_hit = float(executable.low) <= stop if is_buy else float(executable.high) >= stop
            if stop_hit:
                raw_exit = min(stop, float(executable.open)) if is_buy else max(stop, float(executable.open))
                exit_price = raw_exit - direction * slippage
                exit_time, exit_reason = timestamp, "protective_or_trailing_stop"
                break

            if use_medium_exit and boundary is not None and boundary > signal_index + 1:
                completed = boundary - 1
                medium_value = medium[completed]
                if medium_value is not None:
                    trend_exit = (
                        float(h4_bid.close.iloc[completed]) <= float(medium_value)
                        if is_buy else float(h4_bid.close.iloc[completed]) >= float(medium_value)
                    )
                    if trend_exit:
                        raw_exit = float(bid_bar.open if is_buy else ask_bar.open)
                        exit_price = raw_exit - direction * slippage
                        exit_time, exit_reason = timestamp, "medium_ema_cross"
                        break
            if timestamp >= deadline:
                raw_exit = float(bid_bar.open if is_buy else ask_bar.open)
                exit_price = raw_exit - direction * slippage
                exit_time, exit_reason = timestamp, "maximum_holding_period"
                break

        if exit_time is None or exit_price is None:
            continue
        days = max((exit_time - entry_time).total_seconds() / 86400.0, 0.0)
        price_pnl_atr = direction * (exit_price - entry) / signal.atr
        financing_atr = days * ADVERSE_FINANCING_RATE * entry / (365.0 * signal.atr)
        rows.append({
            "instrument": instrument,
            "signal_time": common_h4[signal_index],
            "entry_time": entry_time,
            "exit_time": exit_time,
            "side": signal.side.value,
            "entry_price": entry,
            "exit_price": exit_price,
            "entry_atr": signal.atr,
            "holding_days": days,
            "exit_reason": exit_reason,
            "price_pnl_atr": price_pnl_atr,
            "financing_atr": financing_atr,
            "net_pnl_atr": price_pnl_atr + financing_atr,
        })
        unavailable_until = exit_time
    return pd.DataFrame(rows)


def metrics(frame: pd.DataFrame) -> dict[str, Any]:
    if frame.empty:
        return {"trades": 0, "profit_factor": 0.0, "net_atr": 0.0, "win_rate": 0.0}
    pnl = frame.net_pnl_atr.astype(float)
    gross_profit = float(pnl[pnl > 0].sum())
    gross_loss = float(-pnl[pnl < 0].sum())
    return {
        "trades": int(len(frame)),
        "wins": int((pnl > 0).sum()),
        "win_rate": float((pnl > 0).mean()),
        "profit_factor": gross_profit / gross_loss if gross_loss else 99.9,
        "net_atr": float(pnl.sum()),
        "mean_atr": float(pnl.mean()),
        "median_atr": float(pnl.median()),
        "average_holding_days": float(frame.holding_days.mean()),
    }


def period_report(frame: pd.DataFrame, start: str, end: str) -> dict[str, Any]:
    selected = frame[(frame.entry_time >= pd.Timestamp(start, tz="UTC")) & (frame.entry_time < pd.Timestamp(end, tz="UTC"))]
    by_instrument = {name: metrics(group) for name, group in selected.groupby("instrument")}
    by_year = {str(year): metrics(group) for year, group in selected.groupby(selected.entry_time.dt.year)}
    return {"combined": metrics(selected), "by_instrument": by_instrument, "by_year": by_year}


def run(spec_path: Path = SPEC, report_path: Path = REPORT, trades_path: Path = TRADES) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if spec["catalog_id"] != PROFILE7_SCHEMA:
        raise ValueError("implementation and frozen Profile 7 specification differ")
    frames = [simulate_instrument(name, *SOURCES[name]) for name in spec["research_sequence"]["development"]["instruments"]]
    trades = pd.concat(frames, ignore_index=True).sort_values(["entry_time", "instrument"])
    periods = {
        "development_2015_2020": period_report(trades, "2015-01-01", "2021-01-01"),
        "chronological_validation_2021_2024": period_report(trades, "2021-01-01", "2025-01-01"),
        "temporal_test_2025_2026": period_report(trades, "2025-01-01", "2027-01-01"),
        "all": {"combined": metrics(trades)},
    }
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY_ORDERLESS",
        "strategy_schema": PROFILE7_SCHEMA,
        "frozen_spec": {"path": str(spec_path), "sha256": sha256(spec_path)},
        "costs": {"embedded_bid_ask_spread": True, "slippage_pips_per_side": SLIPPAGE_PIPS_PER_SIDE, "adverse_annual_financing_rate": ADVERSE_FINANCING_RATE},
        "periods": periods,
        "deployment_changed": False,
    }
    trades_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    trades.to_csv(trades_path, index=False, compression="gzip")
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, value in periods.items():
        combined = value["combined"]
        print(f"{name}: trades={combined['trades']} PF={combined['profit_factor']:.3f} net={combined['net_atr']:.1f}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", default=str(SPEC))
    parser.add_argument("--report", default=str(REPORT))
    parser.add_argument("--trades", default=str(TRADES))
    args = parser.parse_args()
    run(Path(args.spec), Path(args.report), Path(args.trades))


if __name__ == "__main__":
    main()
