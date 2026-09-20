"""Compare RSI-mean, RSI-band, and MACD-histogram exits on frozen P5 H3 paths.

All policies act only at a newly reached +0.5-ATR rung.  The entry rule,
1.5-ATR stop, bid/ask execution paths, and cost proxy are identical.  Run after
``h3_exit_policy_panel`` has generated the stop-only rung records.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from quantbrain.market.indicators import macd
from research.oanda_profile5.h3_context_gate_experiment import MODERN, PANEL, PRE, metrics
from research.oanda_profile5.h3_context_gate_panel import INSTRUMENTS
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay
from research.oanda_profile5.h3_rsi_exit import HAC_LAGS, hac_mean_standard_error
from research.oanda_profile5.timeframe_sweep import _frame


ROOT = Path(__file__).resolve().parents[2]
REPORT = (
    ROOT
    / "artifacts"
    / "oanda_profile5_h3_context_gate"
    / "reports"
    / "stat_exit_comparison.json"
)
WINDOW = 30
T_CRITICAL_5PCT_DF29 = 1.6991270265334972
RSI_WEAK_LEVEL = 60.0
RSI_EXHAUSTION_LEVEL = 70.0


def _histogram_statistics(rungs: pd.DataFrame) -> pd.DataFrame:
    """Attach directional 30-M15 MACD(10,21,7) histogram statistics."""

    pieces: list[pd.DataFrame] = []
    for name in MODERN + PRE:
        selected = rungs[rungs.panel_name == name].copy()
        panel = pd.read_csv(
            PANEL / f"panel_{name}.csv.gz",
            usecols=["signal_time", "decision_time"],
            parse_dates=["signal_time", "decision_time"],
        ).drop_duplicates("signal_time")
        selected = selected.merge(panel, on="signal_time", how="left", validate="many_to_one")

        source_name = INSTRUMENTS[name][0]
        bid = _frame(ROOT / source_name / "raw" / "m15_bid.csv.gz")
        histogram = np.asarray(
            [np.nan if value is None else value for value in macd(bid.close.to_list(), 10, 21, 7)[2]],
            dtype=float,
        )
        start_positions = bid.index.get_indexer(selected.decision_time)
        if (start_positions < 0).any():
            raise ValueError(f"{name}: decision time is absent from the M15 index")
        positions = start_positions + selected.bars.to_numpy(int) - 1
        if (positions < WINDOW - 1).any():
            raise ValueError(f"{name}: missing MACD history for one or more rung records")
        if (positions >= len(bid)).any():
            raise ValueError(f"{name}: rung record extends beyond available M15 data")

        means = np.empty(len(selected), dtype=float)
        errors = np.empty(len(selected), dtype=float)
        for row, (position, side) in enumerate(zip(positions, selected.side)):
            values = histogram[position - WINDOW + 1 : position + 1]
            if np.isnan(values).any():
                means[row] = errors[row] = np.nan
                continue
            directional = values if side == "BUY" else -values
            means[row] = float(directional.mean())
            errors[row] = hac_mean_standard_error(directional, HAC_LAGS)
        selected["hist_mean"] = means
        selected["hist_se"] = errors
        selected["hist_ub"] = means + T_CRITICAL_5PCT_DF29 * errors
        pieces.append(selected.drop(columns=["decision_time"]))
        print(f"prepared {name}: {len(selected):,} rung records", flush=True)
    return pd.concat(pieces, ignore_index=True)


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


def _paired_by_period(compared: pd.DataFrame, baseline: pd.DataFrame, compared_column: str) -> dict:
    joined = baseline[["trade_id", "era", "year", "pnl_rsi_mean_cost"]].merge(
        compared[["trade_id", compared_column]], on="trade_id", validate="one_to_one"
    )
    masks = {
        "modern_2015_2026": joined.era == "modern",
        "development_2015_2020": (joined.era == "modern") & (joined.year <= 2020),
        "recent_2021_2026": (joined.era == "modern") & (joined.year >= 2021),
        "pre2015_holdout": joined.era == "pre2015",
        "all_panels": pd.Series(True, index=joined.index),
    }
    return {
        name: _paired_effect(joined.loc[mask, compared_column], joined.loc[mask, "pnl_rsi_mean_cost"])
        for name, mask in masks.items()
    }


def _paired_effect(left: pd.Series, right: pd.Series) -> dict[str, float | int]:
    difference = left.to_numpy(float) - right.to_numpy(float)
    standard_deviation = float(difference.std(ddof=1))
    t_statistic = (
        float(difference.mean() / standard_deviation * math.sqrt(len(difference)))
        if standard_deviation > 0
        else 0.0
    )
    return {
        "trades": int(len(difference)),
        "mean_atr": float(difference.mean()),
        "net_atr": float(difference.sum()),
        "t_statistic": t_statistic,
        "changed_trades": int((np.abs(difference) > 1e-12).sum()),
    }


def main() -> None:
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)].copy()
    rungs = _histogram_statistics(rungs)

    rsi_weak = rungs.rsi_ub < RSI_WEAK_LEVEL
    rsi_exhausted = (
        rungs.rsi_mean - T_CRITICAL_5PCT_DF29 * rungs.rsi_se
        > RSI_EXHAUSTION_LEVEL
    )
    policies = {
        "rsi_mean": rsi_weak,
        "rsi_band": rsi_weak | rsi_exhausted,
        "histogram": rungs.hist_ub < 0.0,
    }

    outputs: dict[str, pd.DataFrame] = {}
    report: dict[str, object] = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "entry_and_path": "frozen Profile 5 H3 breakout; stop-only path records",
            "stop_atr": 1.5,
            "checkpoints_atr": 0.5,
            "window": "30 completed M15 observations",
            "rsi_mean": "exit when upper HAC/Student bound is below directional RSI 60",
            "rsi_band": "RSI-mean exit OR lower HAC/Student bound above directional RSI 70",
            "histogram": "exit when upper HAC/Student bound is below zero for directional MACD(10,21,7) histogram",
            "costs": "embedded bid/ask spread plus frozen per-trade slippage/financing proxy",
        },
        "policies": {},
    }
    for name, flag in policies.items():
        output = replay(rungs, trades, flag.fillna(False), name)
        output["panel_name"] = output.trade_id.str.split("|", n=1).str[0]
        outputs[name] = output
        first_exits = (
            rungs.assign(exit_flag=flag.fillna(False))
            .loc[lambda frame: frame.exit_flag]
            .drop_duplicates("trade_id")
        )
        report["policies"][name] = {
            "summaries": _summaries(output, f"pnl_{name}_cost"),
            "gross_summaries": _summaries(output, f"pnl_{name}"),
            "exited_trades": int(first_exits.trade_id.nunique()),
            "exit_rate": float(first_exits.trade_id.nunique() / len(trades)),
            "mean_exit_rung_atr": (
                float(first_exits.rung.mean() * 0.5) if len(first_exits) else None
            ),
        }

    base = outputs["rsi_mean"].sort_values("trade_id")
    for name in ("rsi_band", "histogram"):
        compared = outputs[name].sort_values("trade_id")
        report["policies"][name]["paired_vs_rsi_mean"] = _paired_by_period(
            compared, base, f"pnl_{name}_cost"
        )

    report["rsi_band_trigger_counts"] = {
        "weak_records": int(rsi_weak.sum()),
        "exhaustion_records": int(rsi_exhausted.sum()),
        "exhaustion_only_records": int((rsi_exhausted & ~rsi_weak).sum()),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for name, output in outputs.items():
        summary = report["policies"][name]["summaries"]
        print(f"\n{name}")
        for period in ("development_2015_2020", "recent_2021_2026", "modern_2015_2026", "pre2015_holdout"):
            result = summary[period]
            print(
                f"  {period}: n={result['trades']} PF={result['pf']:.3f} "
                f"mean={result['mean']:+.3f} net={result['net']:+.1f} "
                f"DD={result['max_dd']:.1f}"
            )
    print(f"\nsaved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
