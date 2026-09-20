"""Tune the P5 latest-30 M15 RSI null-mean threshold chronologically.

The one-sided 5% Student/HAC rule is fixed.  Only the null mean changes.  The
best threshold is selected on 2015-2020 and then frozen for evaluation on
2021-2026 and the pre-2015 reverse-time holdout.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_profile5.h3_context_gate_experiment import MODERN, PRE, metrics
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay


ROOT = Path(__file__).resolve().parents[2]
REPORT = (
    ROOT
    / "artifacts"
    / "oanda_profile5_h3_context_gate"
    / "reports"
    / "rsi_null_threshold_sweep.json"
)
THRESHOLDS = np.round(np.arange(50.0, 70.01, 0.5), 1)
BASELINE = 60.0


def _periods(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {
        "development_2015_2020": frame[(frame.era == "modern") & (frame.year <= 2020)],
        "recent_2021_2026": frame[(frame.era == "modern") & (frame.year >= 2021)],
        "modern_2015_2026": frame[frame.era == "modern"],
        "pre2015_holdout": frame[frame.era == "pre2015"],
    }


def _summaries(frame: pd.DataFrame, column: str) -> dict[str, dict]:
    result = {name: metrics(group, column) for name, group in _periods(frame).items()}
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
    joined = baseline[["trade_id", "era", "year", "pnl_t60_0_cost"]].rename(
        columns={"pnl_t60_0_cost": "baseline"}
    ).merge(
        compared[["trade_id", column]].rename(columns={column: "compared"}),
        on="trade_id",
        validate="one_to_one",
    )
    return {
        name: _paired_effect(
            joined.loc[group.index, "compared"], joined.loc[group.index, "baseline"]
        )
        for name, group in _periods(joined).items()
    } | {
        "all_panels": _paired_effect(joined.compared, joined.baseline)
    }


def main() -> None:
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)].copy()
    outputs: dict[float, pd.DataFrame] = {}
    results: dict[str, dict] = {}

    for threshold in THRESHOLDS:
        label = f"t{threshold:.1f}".replace(".", "_")
        flag = rungs.rsi_ub < threshold
        output = replay(rungs, trades, flag, label)
        output["panel_name"] = output.trade_id.str.split("|", n=1).str[0]
        output = output.sort_values("trade_id")
        outputs[float(threshold)] = output
        first_exit = (
            rungs.assign(exit_flag=flag)
            .loc[lambda frame: frame.exit_flag]
            .sort_values(["trade_id", "rung"])
            .drop_duplicates("trade_id")
        )
        results[f"{threshold:.1f}"] = {
            "threshold": float(threshold),
            "summaries": _summaries(output, f"pnl_{label}_cost"),
            "exited_trades": int(first_exit.trade_id.nunique()),
            "exit_rate": float(first_exit.trade_id.nunique() / len(trades)),
            "mean_exit_rung_atr": float(first_exit.rung.mean() * 0.5),
        }

    ranking = sorted(
        (float(value) for value in THRESHOLDS),
        key=lambda threshold: results[f"{threshold:.1f}"]["summaries"]["development_2015_2020"]["net"],
        reverse=True,
    )
    selected = ranking[0]
    selected_label = f"t{selected:.1f}".replace(".", "_")
    selected_output = outputs[selected]
    baseline_output = outputs[BASELINE]
    paired = _paired_by_period(
        selected_output, baseline_output, f"pnl_{selected_label}_cost"
    )

    best_by_period = {}
    for period in ("development_2015_2020", "recent_2021_2026", "pre2015_holdout"):
        best = max(
            (float(value) for value in THRESHOLDS),
            key=lambda threshold: results[f"{threshold:.1f}"]["summaries"][period]["net"],
        )
        best_by_period[period] = {
            "threshold": best,
            "metrics": results[f"{best:.1f}"]["summaries"][period],
        }

    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "entry": "frozen Profile 5 H3 breakout",
            "exit_schedule": "every newly reached +0.5-ATR rung",
            "indicator": "latest 30 completed M15 directional RSI(14) observations",
            "test": "exit when mean + one-sided 5% Student/HAC margin is below threshold",
            "threshold_grid": [float(THRESHOLDS[0]), float(THRESHOLDS[-1]), 0.5],
            "selection": "maximum costed net ATR on 2015-2020 only; validation periods never select",
            "costs": "embedded bid/ask spread plus frozen per-trade slippage/financing proxy",
        },
        "baseline_threshold": BASELINE,
        "selected_on_development": selected,
        "development_ranking": ranking,
        "best_by_period_post_hoc": best_by_period,
        "selected_paired_vs_60": paired,
        "thresholds": results,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"selected on development: {selected:.1f}")
    for threshold in sorted(set([BASELINE, selected] + ranking[:5])):
        summary = results[f"{threshold:.1f}"]["summaries"]
        print(f"\nthreshold {threshold:.1f}")
        for period in (
            "development_2015_2020",
            "recent_2021_2026",
            "modern_2015_2026",
            "pre2015_holdout",
        ):
            value = summary[period]
            print(
                f"  {period}: PF={value['pf']:.3f} mean={value['mean']:+.3f} "
                f"net={value['net']:+.1f} DD={value['max_dd']:.1f}"
            )
    print("\nbest thresholds after the fact:", best_by_period)
    print("selected-vs-60 paired effects:", paired)
    print(f"saved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
