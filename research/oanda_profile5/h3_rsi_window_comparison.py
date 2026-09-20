"""Compare P5 RSI exits using market history versus post-entry-only history.

Both policies use the frozen 30-observation directional RSI-mean test at newly
reached +0.5-ATR rungs.  ``latest_market_30`` may include observations before
entry; ``wait_30_post_entry`` skips every rung reached before 30 completed M15
bars have elapsed after entry.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_profile5.h3_context_gate_experiment import MODERN, PANEL, PRE, metrics
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay


ROOT = Path(__file__).resolve().parents[2]
REPORT = (
    ROOT
    / "artifacts"
    / "oanda_profile5_h3_context_gate"
    / "reports"
    / "rsi_window_comparison.json"
)
WINDOW = 30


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


def _paired_by_period(compared: pd.DataFrame, baseline: pd.DataFrame) -> dict[str, dict]:
    joined = baseline[["trade_id", "era", "year", "pnl_latest_market_30_cost"]].merge(
        compared[["trade_id", "pnl_wait_30_post_entry_cost"]],
        on="trade_id",
        validate="one_to_one",
    )
    masks = {
        "development_2015_2020": (joined.era == "modern") & (joined.year <= 2020),
        "recent_2021_2026": (joined.era == "modern") & (joined.year >= 2021),
        "modern_2015_2026": joined.era == "modern",
        "pre2015_holdout": joined.era == "pre2015",
        "all_panels": pd.Series(True, index=joined.index),
    }
    return {
        name: _paired_effect(
            joined.loc[mask, "pnl_wait_30_post_entry_cost"],
            joined.loc[mask, "pnl_latest_market_30_cost"],
        )
        for name, mask in masks.items()
    }


def main() -> None:
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)].copy()

    policies = {
        "latest_market_30": rungs.rsi_rejected == 1,
        "wait_30_post_entry": (rungs.rsi_rejected == 1) & (rungs.bars >= WINDOW),
    }
    outputs: dict[str, pd.DataFrame] = {}
    report: dict[str, object] = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "common_rule": "directional RSI(14), 30 observations, HAC/Student upper bound below 60, newly reached +0.5-ATR rungs",
            "latest_market_30": "use the latest 30 completed market M15 bars, including pre-entry history at early rungs",
            "wait_30_post_entry": "do not evaluate any rung until 30 completed M15 bars have elapsed after entry",
            "entry_and_path": "frozen Profile 5 H3 breakout, 1.5-ATR stop, stop-only rung records",
            "costs": "embedded bid/ask spread plus frozen per-trade slippage/financing proxy",
        },
        "policies": {},
    }
    for name, flag in policies.items():
        output = replay(rungs, trades, flag, name)
        output["panel_name"] = output.trade_id.str.split("|", n=1).str[0]
        outputs[name] = output
        first_exit = (
            rungs.assign(exit_flag=flag)
            .loc[lambda frame: frame.exit_flag]
            .sort_values(["trade_id", "rung"])
            .drop_duplicates("trade_id")
        )
        report["policies"][name] = {
            "summaries": _summaries(output, f"pnl_{name}_cost"),
            "gross_summaries": _summaries(output, f"pnl_{name}"),
            "exited_trades": int(first_exit.trade_id.nunique()),
            "exit_rate": float(first_exit.trade_id.nunique() / len(trades)),
            "mean_exit_rung_atr": float(first_exit.rung.mean() * 0.5),
            "median_exit_bar": float(first_exit.bars.median()),
        }

    baseline = outputs["latest_market_30"].sort_values("trade_id")
    compared = outputs["wait_30_post_entry"].sort_values("trade_id")
    report["paired_wait_minus_latest"] = _paired_by_period(compared, baseline)
    report["early_rejection_records"] = int(
        ((rungs.rsi_rejected == 1) & (rungs.bars < WINDOW)).sum()
    )
    report["trades_with_early_rejection"] = int(
        rungs.loc[(rungs.rsi_rejected == 1) & (rungs.bars < WINDOW), "trade_id"].nunique()
    )

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name in policies:
        print(f"\n{name}")
        summary = report["policies"][name]["summaries"]
        for period in (
            "development_2015_2020",
            "recent_2021_2026",
            "modern_2015_2026",
            "pre2015_holdout",
        ):
            result = summary[period]
            print(
                f"  {period}: n={result['trades']} PF={result['pf']:.3f} "
                f"mean={result['mean']:+.3f} net={result['net']:+.1f} "
                f"DD={result['max_dd']:.1f}"
            )
    print("\nwait-minus-latest paired effects")
    for period, effect in report["paired_wait_minus_latest"].items():
        print(
            f"  {period}: net={effect['net_atr']:+.1f} "
            f"mean={effect['mean_atr']:+.4f} t={effect['t_statistic']:+.2f} "
            f"changed={effect['changed_trades']}"
        )
    print(f"\nsaved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
