"""Compare P5's latest-30 RSI-mean exit across sampling timeframes.

The P5 H3 entry, 1.5-ATR stop, +0.5-ATR checkpoint schedule, RSI(14),
30-observation mean test, and cost proxy remain fixed.  Only the timeframe used
to build the RSI observations changes.  Higher-timeframe decisions use the
latest fully completed candle, never an in-progress aggregate.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_context_gate_experiment import MODERN, PANEL, PRE, metrics
from research.oanda_profile5.h3_context_gate_panel import INSTRUMENTS
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay
from research.oanda_profile5.h3_rsi_exit import reject_rsi_strength
from research.oanda_profile5.timeframe_sweep import _frame, aggregate


ROOT = Path(__file__).resolve().parents[2]
REPORT = (
    ROOT
    / "artifacts"
    / "oanda_profile5_h3_context_gate"
    / "reports"
    / "rsi_timeframe_comparison.json"
)
TIMEFRAMES = {
    "M15": 15,
    "M30": 30,
    "H1": 60,
    "H2": 120,
    "H3": 180,
    "H4": 240,
}
WINDOW = 30
REFERENCE_LEVEL = 60.0
ALPHA = 0.05


def _summaries(frame: pd.DataFrame, column: str) -> dict[str, dict]:
    periods = {
        "modern_2015_2026": frame[frame.era == "modern"],
        "development_2015_2020": frame[(frame.era == "modern") & (frame.year <= 2020)],
        "recent_2021_2026": frame[(frame.era == "modern") & (frame.year >= 2021)],
        "pre2015_holdout": frame[frame.era == "pre2015"],
    }
    result = {name: metrics(group, column) for name, group in periods.items()}
    result["by_panel"] = {
        name: metrics(group, column) for name, group in frame.groupby("panel_name")
    }
    return result


def _paired_effect(compared: pd.Series, baseline: pd.Series) -> dict[str, float | int]:
    difference = compared.to_numpy(float) - baseline.to_numpy(float)
    standard_deviation = float(difference.std(ddof=1))
    return {
        "trades": int(len(difference)),
        "changed_trades": int((np.abs(difference) > 1e-12).sum()),
        "mean_atr": float(difference.mean()),
        "net_atr": float(difference.sum()),
        "t_statistic": (
            float(difference.mean() / standard_deviation * math.sqrt(len(difference)))
            if standard_deviation > 0
            else 0.0
        ),
    }


def _paired_by_period(compared: pd.DataFrame, baseline: pd.DataFrame, column: str) -> dict:
    joined = baseline[["trade_id", "era", "year", "pnl_M15_cost"]].merge(
        compared[["trade_id", column]], on="trade_id", validate="one_to_one"
    )
    masks = {
        "development_2015_2020": (joined.era == "modern") & (joined.year <= 2020),
        "recent_2021_2026": (joined.era == "modern") & (joined.year >= 2021),
        "modern_2015_2026": joined.era == "modern",
        "pre2015_holdout": joined.era == "pre2015",
        "all_panels": pd.Series(True, index=joined.index),
    }
    return {
        name: _paired_effect(joined.loc[mask, column], joined.loc[mask, "pnl_M15_cost"])
        for name, mask in masks.items()
    }


def _timeframe_flags(rungs: pd.DataFrame) -> pd.DataFrame:
    pieces: list[pd.DataFrame] = []
    for name in MODERN + PRE:
        selected = rungs[rungs.panel_name == name].copy()
        panel = pd.read_csv(
            PANEL / f"panel_{name}.csv.gz",
            usecols=["signal_time", "decision_time"],
            parse_dates=["signal_time", "decision_time"],
        ).drop_duplicates("signal_time")
        selected = selected.merge(panel, on="signal_time", how="left", validate="many_to_one")
        source = ROOT / INSTRUMENTS[name][0] / "raw" / "m15_bid.csv.gz"
        m15 = _frame(source)
        start_positions = m15.index.get_indexer(selected.decision_time)
        if (start_positions < 0).any():
            raise ValueError(f"{name}: decision time is absent from the M15 index")
        rung_positions = start_positions + selected.bars.to_numpy(int) - 1
        if (rung_positions >= len(m15)).any():
            raise ValueError(f"{name}: rung record extends beyond M15 history")
        # A rung decision occurs after this M15 candle has fully closed.
        decision_close_times = m15.index[rung_positions] + pd.Timedelta(minutes=15)

        for label, minutes in TIMEFRAMES.items():
            frame = aggregate(m15, minutes)
            values = np.asarray(
                [np.nan if value is None else value for value in rsi(frame.close.to_list(), 14)],
                dtype=float,
            )
            completed_times = frame.index + pd.Timedelta(minutes=minutes)
            positions = completed_times.searchsorted(decision_close_times, side="right") - 1
            flags = np.zeros(len(selected), dtype=bool)
            for row, (position, side) in enumerate(zip(positions, selected.side)):
                if position < WINDOW - 1:
                    continue
                window = values[position - WINDOW + 1 : position + 1]
                if np.isnan(window).any():
                    continue
                directional = window if side == "BUY" else 100.0 - window
                flags[row] = reject_rsi_strength(
                    directional, REFERENCE_LEVEL, ALPHA, "student_t"
                )[0]
            selected[f"reject_{label}"] = flags
        pieces.append(selected.drop(columns=["decision_time"]))
        print(f"prepared {name}: {len(selected):,} rung records", flush=True)

    combined = pd.concat(pieces, ignore_index=True)
    expected = combined.rsi_rejected.fillna(0).astype(bool).to_numpy()
    observed = combined.reject_M15.to_numpy()
    mismatches = int((expected != observed).sum())
    if mismatches:
        raise AssertionError(f"M15 parity failed for {mismatches} rung records")
    return combined


def main() -> None:
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)].copy()
    rungs = _timeframe_flags(rungs)

    report: dict[str, object] = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "entry": "frozen Profile 5 H3 breakout",
            "stop_atr": 1.5,
            "checkpoint_atr": 0.5,
            "indicator": "MetaTrader-aligned bid-close RSI(14)",
            "sample": "latest 30 fully completed timeframe RSI observations",
            "exit": "upper HAC/Student confidence bound below directional RSI 60",
            "costs": "embedded bid/ask spread plus frozen per-trade slippage/financing proxy",
            "selection": "rank on 2015-2020 development, verify on 2021-2026 and pre-2015",
        },
        "timeframes": {},
        "m15_parity_mismatches": 0,
    }
    outputs: dict[str, pd.DataFrame] = {}
    for label in TIMEFRAMES:
        flag = rungs[f"reject_{label}"]
        output = replay(rungs, trades, flag, label)
        output["panel_name"] = output.trade_id.str.split("|", n=1).str[0]
        outputs[label] = output.sort_values("trade_id")
        first_exit = (
            rungs.assign(exit_flag=flag)
            .loc[lambda frame: frame.exit_flag]
            .sort_values(["trade_id", "rung"])
            .drop_duplicates("trade_id")
        )
        report["timeframes"][label] = {
            "minutes": TIMEFRAMES[label],
            "summaries": _summaries(output, f"pnl_{label}_cost"),
            "gross_summaries": _summaries(output, f"pnl_{label}"),
            "exited_trades": int(first_exit.trade_id.nunique()),
            "exit_rate": float(first_exit.trade_id.nunique() / len(trades)),
            "mean_exit_rung_atr": float(first_exit.rung.mean() * 0.5),
            "median_exit_bar_m15": float(first_exit.bars.median()),
        }

    baseline = outputs["M15"]
    for label in list(TIMEFRAMES)[1:]:
        report["timeframes"][label]["paired_vs_M15"] = _paired_by_period(
            outputs[label], baseline, f"pnl_{label}_cost"
        )

    development_ranking = sorted(
        TIMEFRAMES,
        key=lambda label: report["timeframes"][label]["summaries"]["development_2015_2020"]["net"],
        reverse=True,
    )
    report["development_ranking"] = development_ranking
    report["selected_on_development"] = development_ranking[0]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for label in TIMEFRAMES:
        summary = report["timeframes"][label]["summaries"]
        print(f"\n{label}")
        for period in (
            "development_2015_2020",
            "recent_2021_2026",
            "modern_2015_2026",
            "pre2015_holdout",
        ):
            result = summary[period]
            print(
                f"  {period}: PF={result['pf']:.3f} mean={result['mean']:+.3f} "
                f"net={result['net']:+.1f} DD={result['max_dd']:.1f}"
            )
    print(f"\nselected on development: {development_ranking[0]}")
    print(f"saved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
