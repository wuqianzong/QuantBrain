"""Compare H3 Profile 5 signals with year/side-matched random H3 entries."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.market.indicators import atr
from quantbrain.strategies.profile5 import (
    PROFILE5_STOP_ATR_MULTIPLE,
    PROFILE5_TARGET_ATR_MULTIPLE,
)
from research.oanda_profile5.h3_pipeline import HORIZON_M15_BARS
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame, aggregate


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/null_benchmark.json")
RANDOM_DRAWS = 5000
RANDOM_SEED = 9383401


def _first(values: np.ndarray) -> int | None:
    locations = np.flatnonzero(values)
    return int(locations[0]) if len(locations) else None


def _outcome(
    side: str,
    entry: float,
    barrier_atr: float,
    start: int,
    bid_low: np.ndarray,
    bid_high: np.ndarray,
    ask_low: np.ndarray,
    ask_high: np.ndarray,
) -> int:
    direction = 1.0 if side == "BUY" else -1.0
    stop = entry - direction * PROFILE5_STOP_ATR_MULTIPLE * barrier_atr
    target = entry + direction * PROFILE5_TARGET_ATR_MULTIPLE * barrier_atr
    stop_index = _first(
        bid_low[start : start + HORIZON_M15_BARS] <= stop
        if side == "BUY"
        else ask_high[start : start + HORIZON_M15_BARS] >= stop
    )
    target_index = _first(
        bid_high[start : start + HORIZON_M15_BARS] >= target
        if side == "BUY"
        else ask_low[start : start + HORIZON_M15_BARS] <= target
    )
    return int(target_index is not None and (stop_index is None or target_index < stop_index))


def _pf(wins: float, trades: int) -> float:
    losses = trades - wins
    return float(
        wins * PROFILE5_TARGET_ATR_MULTIPLE / (losses * PROFILE5_STOP_ATR_MULTIPLE)
        if losses
        else 99.9
    )


def benchmark(source: Path, dataset: Path, report_path: Path) -> dict[str, Any]:
    signals = pd.read_csv(dataset)
    signals["signal_time"] = pd.to_datetime(signals.signal_time, utc=True)
    signals["year"] = signals.signal_time.dt.year
    m15_bid = _frame(source / "raw" / "m15_bid.csv.gz")
    m15_ask = _frame(source / "raw" / "m15_ask.csv.gz")
    common = m15_bid.index.intersection(m15_ask.index)
    m15_bid, m15_ask = m15_bid.loc[common], m15_ask.loc[common]
    h3_bid, h3_ask = aggregate(m15_bid, 180), aggregate(m15_ask, 180)
    h3_common = h3_bid.index.intersection(h3_ask.index)
    h3_bid, h3_ask = h3_bid.loc[h3_common], h3_ask.loc[h3_common]
    atr_values = atr(h3_bid.high.tolist(), h3_bid.low.tolist(), h3_bid.close.tolist(), 14)
    m15_position = {timestamp: index for index, timestamp in enumerate(common)}
    signal_times = set(signals.signal_time)
    arrays = {
        "bid_low": m15_bid.low.to_numpy(),
        "bid_high": m15_bid.high.to_numpy(),
        "ask_low": m15_ask.low.to_numpy(),
        "ask_high": m15_ask.high.to_numpy(),
    }
    controls = []
    for index in range(100, len(h3_bid) - 1):
        signal_time = h3_bid.index[index]
        if signal_time in signal_times or atr_values[index] is None:
            continue
        entry_time = h3_bid.index[index + 1]
        start = m15_position.get(entry_time)
        if start is None or start + HORIZON_M15_BARS > len(common):
            continue
        for side in ("BUY", "SELL"):
            entry = float(h3_ask.open.iloc[index + 1] if side == "BUY" else h3_bid.open.iloc[index + 1])
            controls.append(
                {
                    "year": signal_time.year,
                    "side": side,
                    "LABEL": _outcome(side, entry, float(atr_values[index]), start, **arrays),
                }
            )
    controls = pd.DataFrame(controls)
    rng = np.random.default_rng(RANDOM_SEED)

    comparisons = []
    for name, year_filter in (
        ("all_2015_2026", lambda years: years >= 2015),
        ("recent_2021_2026", lambda years: years >= 2021),
    ):
        selected_signals = signals[year_filter(signals.year)]
        observed_wins = int(selected_signals.LABEL.sum())
        random_wins = np.zeros(RANDOM_DRAWS, dtype=float)
        for (year, side), group in selected_signals.groupby(["year", "side"]):
            pool = controls[(controls.year == year) & (controls.side == side)].LABEL.to_numpy()
            count = len(group)
            for draw in range(RANDOM_DRAWS):
                random_wins[draw] += rng.choice(pool, size=count, replace=False).sum()
        comparisons.append(
            {
                "period": name,
                "signals": len(selected_signals),
                "observed_wins": observed_wins,
                "observed_win_rate": observed_wins / len(selected_signals),
                "observed_implied_profit_factor": _pf(observed_wins, len(selected_signals)),
                "matched_random": {
                    "draws": RANDOM_DRAWS,
                    "mean_win_rate": float(random_wins.mean() / len(selected_signals)),
                    "mean_implied_profit_factor": _pf(float(random_wins.mean()), len(selected_signals)),
                    "win_rate_p05": float(np.quantile(random_wins, 0.05) / len(selected_signals)),
                    "win_rate_p95": float(np.quantile(random_wins, 0.95) / len(selected_signals)),
                    "fraction_at_least_observed_wins": float(np.mean(random_wins >= observed_wins)),
                },
            }
        )
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "RESEARCH_DIRECTION_AUDIT",
        "control": "random non-signal H3 bars matched to each signal year's BUY/SELL counts",
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(signals)},
        "random_seed": RANDOM_SEED,
        "comparisons": comparisons,
        "limitations": [
            "The null controls time and side mix, but not every market-regime characteristic.",
            "This is a per-signal barrier comparison, not a portfolio simulation.",
        ],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(comparisons, indent=2))
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    benchmark(Path(args.source), Path(args.dataset), Path(args.report))


if __name__ == "__main__":
    main()
