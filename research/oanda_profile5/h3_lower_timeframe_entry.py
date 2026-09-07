"""Test lower-timeframe entry timing for completed H3 Profile 5 signals."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.strategies.profile5 import (
    PROFILE5_STOP_ATR_MULTIPLE,
    PROFILE5_TARGET_ATR_MULTIPLE,
)
from quantbrain.strategies.profile5_h3 import PROFILE5_H3_SCHEMA, PROFILE5_H3_STRATEGY_ID
from research.oanda_profile5.h3_entry_sweep import _wilson_95
from research.oanda_profile5.h3_pipeline import HORIZON_M15_BARS, _label
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame, aggregate


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/lower_timeframe_entry_sweep.json"
)
LOWER_TIMEFRAMES = {"M15": 15, "M30": 30, "H1": 60}
ENTRY_RULES = ("directional_confirmation", "band_retest_resume", "signal_extreme_break")
DEVELOPMENT_END_YEAR = 2020
WAIT_HOURS = 3
MINIMUM_DEVELOPMENT_ENTRIES = 200


def entry_condition(rule: str, side: OrderSide, bar: pd.Series, signal: pd.Series) -> bool:
    direction_aligned = bar.close > bar.open if side is OrderSide.BUY else bar.close < bar.open
    remains_outside = (
        bar.close > signal.signal_band
        if side is OrderSide.BUY
        else bar.close < signal.signal_band
    )
    if rule == "directional_confirmation":
        return bool(direction_aligned and remains_outside)
    if rule == "band_retest_resume":
        touches_band = (
            bar.low <= signal.signal_band
            if side is OrderSide.BUY
            else bar.high >= signal.signal_band
        )
        return bool(touches_band and direction_aligned and remains_outside)
    if rule == "signal_extreme_break":
        return bool(
            bar.close > signal.signal_high
            if side is OrderSide.BUY
            else bar.close < signal.signal_low
        )
    raise ValueError(f"unsupported entry rule: {rule}")


def _metrics(entries: pd.DataFrame, candidate_count: int) -> dict[str, Any]:
    trades = len(entries)
    wins = int(entries.LABEL.sum()) if trades else 0
    losses = trades - wins
    yearly = []
    if trades:
        for year, group in entries.groupby(entries.signal_time.dt.year):
            year_wins, year_trades = int(group.LABEL.sum()), len(group)
            year_losses = year_trades - year_wins
            yearly.append(
                {
                    "year": int(year),
                    "entries": year_trades,
                    "win_rate": year_wins / year_trades,
                    "implied_profit_factor": (
                        year_wins * PROFILE5_TARGET_ATR_MULTIPLE
                        / (year_losses * PROFILE5_STOP_ATR_MULTIPLE)
                        if year_losses
                        else 99.9
                    ),
                }
            )
    net = wins * PROFILE5_TARGET_ATR_MULTIPLE - losses * PROFILE5_STOP_ATR_MULTIPLE
    return {
        "h3_candidates": candidate_count,
        "entries": trades,
        "fill_rate": trades / candidate_count if candidate_count else 0.0,
        "wins": wins,
        "win_rate": wins / trades if trades else None,
        "win_rate_wilson_95": _wilson_95(wins, trades),
        "implied_profit_factor": (
            wins * PROFILE5_TARGET_ATR_MULTIPLE
            / (losses * PROFILE5_STOP_ATR_MULTIPLE)
            if losses
            else (99.9 if wins else None)
        ),
        "net_atr_units": net,
        "net_atr_per_h3_candidate": net / candidate_count if candidate_count else 0.0,
        "median_wait_minutes": float(entries.wait_minutes.median()) if trades else None,
        "yearly": yearly,
    }


def _simulate_variant(
    candidates: pd.DataFrame,
    m15_bid: pd.DataFrame,
    m15_ask: pd.DataFrame,
    timeframe: str,
    rule: str,
) -> pd.DataFrame:
    minutes = LOWER_TIMEFRAMES[timeframe]
    bid = aggregate(m15_bid, minutes)
    ask = aggregate(m15_ask, minutes)
    aligned = bid.index.intersection(ask.index)
    bid, ask = bid.loc[aligned], ask.loc[aligned]
    m15_positions = {timestamp: index for index, timestamp in enumerate(m15_bid.index)}
    entries = []

    for signal in candidates.itertuples(index=False):
        side = OrderSide(signal.side)
        decision_time = signal.decision_time
        eligible = bid[(bid.index >= decision_time) & (bid.index < decision_time + pd.Timedelta(hours=WAIT_HOURS))]
        entry_time = None
        for bar_time, bar in eligible.iterrows():
            if entry_condition(rule, side, bar, signal):
                candidate_entry_time = bar_time + pd.Timedelta(minutes=minutes)
                if candidate_entry_time in aligned:
                    entry_time = candidate_entry_time
                break
        if entry_time is None:
            continue
        start = m15_positions.get(entry_time)
        if start is None or start + HORIZON_M15_BARS > len(m15_bid):
            continue
        entry_price = float(ask.loc[entry_time].open if side is OrderSide.BUY else bid.loc[entry_time].open)
        direction = 1.0 if side is OrderSide.BUY else -1.0
        stop_loss = entry_price - direction * PROFILE5_STOP_ATR_MULTIPLE * signal.barrier_atr_h3
        take_profit = entry_price + direction * PROFILE5_TARGET_ATR_MULTIPLE * signal.barrier_atr_h3
        label, resolution, ambiguous = _label(
            side,
            stop_loss,
            take_profit,
            m15_bid.iloc[start : start + HORIZON_M15_BARS],
            m15_ask.iloc[start : start + HORIZON_M15_BARS],
        )
        entries.append(
            {
                "signal_time": signal.signal_time,
                "entry_time": entry_time,
                "side": signal.side,
                "entry_price": entry_price,
                "wait_minutes": (entry_time - decision_time).total_seconds() / 60.0,
                "LABEL": label,
                "resolution_m15_bars": resolution,
                "ambiguous": ambiguous,
            }
        )
    return pd.DataFrame(entries)


def analyze(source: Path, dataset: Path, report_path: Path) -> dict[str, Any]:
    candidates = pd.read_csv(dataset)
    for name in ("signal_time", "decision_time", "label_end_time"):
        candidates[name] = pd.to_datetime(candidates[name], utc=True)
    m15_bid = _frame(source / "raw" / "m15_bid.csv.gz")
    m15_ask = _frame(source / "raw" / "m15_ask.csv.gz")
    common = m15_bid.index.intersection(m15_ask.index)
    m15_bid, m15_ask = m15_bid.loc[common], m15_ask.loc[common]
    dev_candidates = candidates[candidates.signal_time.dt.year <= DEVELOPMENT_END_YEAR]
    test_candidates = candidates[candidates.signal_time.dt.year > DEVELOPMENT_END_YEAR]

    results = []
    baseline_entries = candidates.rename(columns={"decision_time": "entry_time"}).copy()
    baseline_entries["wait_minutes"] = 0.0
    for timeframe, rule, entries in [("H3", "immediate", baseline_entries)]:
        dev_entries = entries[entries.signal_time.dt.year <= DEVELOPMENT_END_YEAR]
        test_entries = entries[entries.signal_time.dt.year > DEVELOPMENT_END_YEAR]
        results.append(
            {
                "entry_timeframe": timeframe,
                "entry_rule": rule,
                "development_2015_2020": _metrics(dev_entries, len(dev_candidates)),
                "test_2021_2026": _metrics(test_entries, len(test_candidates)),
            }
        )

    for timeframe in LOWER_TIMEFRAMES:
        for rule in ENTRY_RULES:
            entries = _simulate_variant(candidates, m15_bid, m15_ask, timeframe, rule)
            if not entries.empty:
                entries["signal_time"] = pd.to_datetime(entries.signal_time, utc=True)
            dev_entries = entries[entries.signal_time.dt.year <= DEVELOPMENT_END_YEAR] if not entries.empty else entries
            test_entries = entries[entries.signal_time.dt.year > DEVELOPMENT_END_YEAR] if not entries.empty else entries
            results.append(
                {
                    "entry_timeframe": timeframe,
                    "entry_rule": rule,
                    "development_2015_2020": _metrics(dev_entries, len(dev_candidates)),
                    "test_2021_2026": _metrics(test_entries, len(test_candidates)),
                }
            )
            print(
                f"{timeframe} {rule}: dev entries={len(dev_entries)} "
                f"PF={results[-1]['development_2015_2020']['implied_profit_factor']} | "
                f"test entries={len(test_entries)} PF={results[-1]['test_2021_2026']['implied_profit_factor']}"
            )

    eligible = [
        result
        for result in results
        if result["development_2015_2020"]["entries"] >= MINIMUM_DEVELOPMENT_ENTRIES
    ]
    selected = max(
        eligible,
        key=lambda item: (
            item["development_2015_2020"]["net_atr_per_h3_candidate"],
            item["development_2015_2020"]["entries"],
        ),
    )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_ONLY",
        "strategy_id": PROFILE5_H3_STRATEGY_ID,
        "strategy_schema": PROFILE5_H3_SCHEMA,
        "setup_timeframe": "H3",
        "entry_timeframes": list(LOWER_TIMEFRAMES),
        "wait_window": "the next H3 candle (3 hours)",
        "risk_contract": {
            "atr": "closed H3 signal candle",
            "stop_atr_multiple": PROFILE5_STOP_ATR_MULTIPLE,
            "target_atr_multiple": PROFILE5_TARGET_ATR_MULTIPLE,
            "horizon_h3_bars_after_entry": 48,
        },
        "selection_contract": {
            "development_years": "2015-2020",
            "test_years": "2021-2026",
            "minimum_development_entries": MINIMUM_DEVELOPMENT_ENTRIES,
            "selection_metric": "net ATR per original H3 candidate, including missed entries as zero",
        },
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "results": results,
        "development_selected_variant": {
            "entry_timeframe": selected["entry_timeframe"],
            "entry_rule": selected["entry_rule"],
            "development_2015_2020": selected["development_2015_2020"],
            "test_2021_2026": selected["test_2021_2026"],
        },
        "deployment_changed": False,
        "limitations": [
            "Only causal market entries at the open after a completed lower-timeframe confirmation are tested.",
            "Missed signals have zero return; overlapping positions and portfolio constraints are not simulated.",
            "Financing, slippage, latency, and rejected orders are not simulated.",
        ],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["development_selected_variant"], indent=2))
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
