"""Predeclared SMA/ATR grid for the Profile 5 RSI checkpoint structure gate.

Tune on modern 2015-2020 only, then report the selected combination unchanged
on modern 2021-2026 and the pre-2015 holdout.  At a new +0.5 entry-ATR rung:

* BUY gate: price < H3 SMA(N), or price >= SMA(N) + K current H3 ATR.
* SELL gate: price > H3 SMA(N), or price <= SMA(N) - K current H3 ATR.

Run: python -m research.oanda_profile5.h3_sma_rsi_exit_gate_sweep
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from quantbrain.market.indicators import atr, sma
from research.oanda_profile5.h3_context_gate_experiment import MODERN, PANEL, PRE, metrics
from research.oanda_profile5.h3_context_gate_panel import INSTRUMENTS
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay
from research.oanda_profile5.timeframe_sweep import _frame


ROOT = Path(__file__).resolve().parents[2]
REPORT = PANEL.parent / "reports" / "h3_sma_rsi_exit_gate_sweep.json"
SMA_PERIODS = (5, 10, 15, 20, 25)
ATR_DISTANCES = (1.0, 1.5, 2.0)


def _label(period: int, distance: float) -> str:
    return f"sma{period}_atr{distance:g}".replace(".", "_")


def _h3_frame(name: str) -> pd.DataFrame:
    frame = pd.read_csv(PANEL / f"h3_bid_{name}.csv.gz", index_col=0, parse_dates=True)
    frame.index = pd.DatetimeIndex(frame.index)
    frame.index = frame.index.tz_localize("UTC") if frame.index.tz is None else frame.index.tz_convert("UTC")
    return frame


def attach_grid(rungs: pd.DataFrame) -> pd.DataFrame:
    pieces: list[pd.DataFrame] = []
    for name in MODERN + PRE:
        selected = rungs[rungs.panel_name == name].copy()
        panel = pd.read_csv(
            PANEL / f"panel_{name}.csv.gz",
            usecols=["signal_time", "decision_time"],
            parse_dates=["signal_time", "decision_time"],
        ).drop_duplicates("signal_time")
        selected = selected.merge(panel, on="signal_time", how="left", validate="many_to_one")
        source = ROOT / INSTRUMENTS[name][0] / "raw"
        bid, ask = _frame(source / "m15_bid.csv.gz"), _frame(source / "m15_ask.csv.gz")
        common = bid.index.intersection(ask.index)
        bid, ask = bid.loc[common], ask.loc[common]
        h3 = _h3_frame(name)

        entry_position = common.get_indexer(selected.decision_time)
        if (entry_position < 0).any():
            raise ValueError(f"{name}: entry absent from M15 data")
        rung_position = entry_position + selected.bars.to_numpy(int) - 1
        rung_close = common[rung_position] + pd.Timedelta(minutes=15)
        h3_position = h3.index.searchsorted(rung_close - pd.Timedelta(minutes=180), side="right") - 1
        if (h3_position < max(SMA_PERIODS) - 1).any():
            raise ValueError(f"{name}: insufficient H3 warmup")

        h3_close = h3.close.astype(float).tolist()
        current_atr = np.asarray(
            [
                np.nan if value is None else value
                for value in atr(
                    h3.high.astype(float).tolist(),
                    h3.low.astype(float).tolist(),
                    h3_close,
                    14,
                )
            ],
            dtype=float,
        )[h3_position]
        is_buy = selected.side.to_numpy() == "BUY"
        executable = np.where(
            is_buy,
            bid.close.to_numpy(float)[rung_position],
            ask.close.to_numpy(float)[rung_position],
        )
        for period in SMA_PERIODS:
            mean = np.asarray(
                [np.nan if value is None else value for value in sma(h3_close, period)], dtype=float
            )[h3_position]
            weak = np.where(is_buy, executable < mean, executable > mean)
            for distance in ATR_DISTANCES:
                extension = np.where(
                    is_buy,
                    executable >= mean + distance * current_atr,
                    executable <= mean - distance * current_atr,
                )
                selected[_label(period, distance)] = weak | extension
        pieces.append(selected.drop(columns=["decision_time"]))
        print(f"prepared {name}: {len(selected):,} rung records", flush=True)
    return pd.concat(pieces, ignore_index=True)


def _period_frames(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {
        "development_2015_2020": frame[(frame.era == "modern") & (frame.year <= 2020)],
        "recent_2021_2026": frame[(frame.era == "modern") & (frame.year >= 2021)],
        "modern_2015_2026": frame[frame.era == "modern"],
        "pre2015_holdout": frame[frame.era == "pre2015"],
    }


def _summaries(frame: pd.DataFrame, column: str) -> dict[str, object]:
    result: dict[str, object] = {
        name: metrics(group, column) for name, group in _period_frames(frame).items()
    }
    result["by_panel"] = {
        name: metrics(group, column) for name, group in frame.groupby("panel_name")
    }
    return result


def _paired(compared: pd.DataFrame, baseline: pd.DataFrame, column: str) -> dict[str, object]:
    joined = baseline[["trade_id", "era", "year", "pnl_baseline_cost"]].merge(
        compared[["trade_id", column]], on="trade_id", validate="one_to_one"
    )
    result: dict[str, object] = {}
    for name, group in _period_frames(joined).items():
        difference = group[column].to_numpy(float) - group.pnl_baseline_cost.to_numpy(float)
        sd = float(difference.std(ddof=1))
        result[name] = {
            "trades": int(len(difference)),
            "changed_trades": int((np.abs(difference) > 1e-12).sum()),
            "net_atr": float(difference.sum()),
            "mean_atr": float(difference.mean()),
            "t_statistic": float(difference.mean() / sd * math.sqrt(len(difference))) if sd else 0.0,
        }
    return result


def main() -> None:
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = attach_grid(rungs[rungs.trade_id.isin(trades.trade_id)].copy())
    rejection = rungs.rsi_rejected == 1

    baseline = replay(rungs, trades, rejection, "baseline")
    baseline["panel_name"] = baseline.trade_id.str.split("|", n=1).str[0]
    candidates: dict[str, object] = {}
    outputs: dict[str, pd.DataFrame] = {}
    for period in SMA_PERIODS:
        for distance in ATR_DISTANCES:
            label = _label(period, distance)
            flag = rejection & rungs[label]
            output = replay(rungs, trades, flag, label)
            output["panel_name"] = output.trade_id.str.split("|", n=1).str[0]
            outputs[label] = output
            first_exit = (
                rungs.assign(exit_flag=flag)
                .loc[lambda frame: frame.exit_flag]
                .sort_values(["trade_id", "rung"])
                .drop_duplicates("trade_id")
            )
            candidates[label] = {
                "sma_period": period,
                "extension_atr": distance,
                "gate_open_rate_at_rungs": float(rungs[label].mean()),
                "exit_rate": float(first_exit.trade_id.nunique() / len(trades)),
                "summaries": _summaries(output, f"pnl_{label}_cost"),
                "paired_vs_baseline": _paired(output, baseline, f"pnl_{label}_cost"),
            }
            development = candidates[label]["summaries"]["development_2015_2020"]
            print(
                f"{label}: gate={rungs[label].mean():.1%} dev PF={development['pf']:.3f} "
                f"net={development['net']:+.1f}",
                flush=True,
            )

    selected_label = max(
        candidates,
        key=lambda name: (
            candidates[name]["summaries"]["development_2015_2020"]["net"],
            -candidates[name]["summaries"]["development_2015_2020"]["max_dd"],
        ),
    )
    baseline_summaries = _summaries(baseline, "pnl_baseline_cost")
    ranking = sorted(
        candidates,
        key=lambda name: candidates[name]["summaries"]["development_2015_2020"]["net"],
        reverse=True,
    )
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "grid": {"sma_periods": SMA_PERIODS, "extension_atr": ATR_DISTANCES},
            "selection": "maximum costed net ATR on modern 2015-2020; max drawdown tie-break",
            "validation": "selected parameters frozen for modern 2021-2026 and pre-2015 holdout",
            "entry_stop_checkpoint": "frozen P5 H3 entry, 1.5 entry-ATR stop, new +0.5 entry-ATR rungs",
            "sample_test": "latest 30 M15 directional RSI(14), HAC/Student upper bound below 60",
            "gate": "directional weak side of H3 SMA, or directionally >= K current H3 ATR beyond SMA",
            "timing": "strict checkpoint; closed gate consumes the rung",
            "costs": "embedded spread plus frozen per-trade slippage/financing proxy",
        },
        "baseline": {"summaries": baseline_summaries},
        "selection": {
            "selected": selected_label,
            "development_ranking": ranking,
            "selected_results": candidates[selected_label],
        },
        "candidates": candidates,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nselected on development: {selected_label}")
    for period in ("development_2015_2020", "recent_2021_2026", "modern_2015_2026", "pre2015_holdout"):
        base = baseline_summaries[period]
        chosen = candidates[selected_label]["summaries"][period]
        print(
            f"{period}: baseline PF={base['pf']:.3f} net={base['net']:+.1f}; "
            f"selected PF={chosen['pf']:.3f} net={chosen['net']:+.1f}; "
            f"delta={chosen['net'] - base['net']:+.1f}"
        )
    print(f"saved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
