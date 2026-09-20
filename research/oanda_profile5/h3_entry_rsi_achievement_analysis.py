"""Measure whether pre-entry M15 RSI mean predicts later P5 ATR achievement.

The feature is the direction-aligned mean of the 30 completed M15 RSI(14)
observations immediately before entry.  The target is the maximum +0.5-ATR
executable-close rung reached on the stop-only path before the 1.5-ATR stop.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr
from sklearn.metrics import roc_auc_score

from research.oanda_profile5.h3_context_gate_experiment import MODERN, PANEL, PRE, metrics


ROOT = Path(__file__).resolve().parents[2]
REPORT = (
    ROOT
    / "artifacts"
    / "oanda_profile5_h3_context_gate"
    / "reports"
    / "entry_rsi_achievement_analysis.json"
)
ACHIEVEMENT_LEVELS = tuple(np.arange(0.5, 5.01, 0.5)) + (7.5, 10.0)
GATE_THRESHOLDS = tuple(np.arange(45.0, 70.01, 1.0))


def _load() -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for name in MODERN + PRE:
        panel = pd.read_csv(
            PANEL / f"panel_{name}.csv.gz", parse_dates=["signal_time"]
        )
        panel = panel[panel.exit_type != "CENSORED"].copy()
        entry = pd.read_csv(
            PANEL / f"entry_m15_{name}.csv.gz", parse_dates=["signal_time"]
        )
        rungs = pd.read_csv(
            PANEL / f"rungs_{name}.csv.gz", usecols=["signal_time", "max_rung_final"]
        )
        rungs["signal_time"] = pd.to_datetime(rungs.signal_time, utc=True)
        maximum = rungs.groupby("signal_time", as_index=False).max_rung_final.max()
        frame = panel.merge(
            entry[["signal_time", "entry_rsi_mean"]],
            on="signal_time",
            how="left",
            validate="one_to_one",
        ).merge(maximum, on="signal_time", how="left", validate="one_to_one")
        frame["max_rung_final"] = frame.max_rung_final.fillna(0).astype(int)
        frame["max_achievement_atr"] = frame.max_rung_final * 0.5
        frame["panel_name"] = name
        frames.append(frame)
    result = pd.concat(frames, ignore_index=True)
    if result.entry_rsi_mean.isna().any():
        raise ValueError("one or more trades lack a causal entry RSI window")
    return result.sort_values("signal_time").reset_index(drop=True)


def _correlation(frame: pd.DataFrame) -> dict[str, float | int]:
    x = frame.entry_rsi_mean.to_numpy(float)
    y = frame.max_achievement_atr.to_numpy(float)
    pearson = pearsonr(x, y)
    spearman = spearmanr(x, y)
    return {
        "trades": int(len(frame)),
        "pearson_r": float(pearson.statistic),
        "pearson_p": float(pearson.pvalue),
        "spearman_r": float(spearman.statistic),
        "spearman_p": float(spearman.pvalue),
    }


def _achievement_table(frame: pd.DataFrame) -> dict[str, dict]:
    result = {}
    score = frame.entry_rsi_mean.to_numpy(float)
    for level in ACHIEVEMENT_LEVELS:
        target = (frame.max_achievement_atr >= level).astype(int).to_numpy()
        result[f"{level:.1f}"] = {
            "level_atr": level,
            "achievement_rate": float(target.mean()),
            "achieved_trades": int(target.sum()),
            "entry_rsi_auc": float(roc_auc_score(target, score)),
            "point_biserial_r": float(pearsonr(score, target).statistic),
            "mean_rsi_achieved": float(score[target == 1].mean()),
            "mean_rsi_not_achieved": float(score[target == 0].mean()),
        }
    return result


def _deciles(frame: pd.DataFrame) -> list[dict]:
    ranked = frame.copy()
    ranked["decile"] = pd.qcut(
        ranked.entry_rsi_mean.rank(method="first"), 10, labels=False
    ) + 1
    rows = []
    for decile, group in ranked.groupby("decile", sort=True):
        pnl = metrics(group, "pnl_cost_atr")
        rows.append(
            {
                "decile": int(decile),
                "trades": int(len(group)),
                "rsi_min": float(group.entry_rsi_mean.min()),
                "rsi_max": float(group.entry_rsi_mean.max()),
                "rsi_mean": float(group.entry_rsi_mean.mean()),
                "mean_max_achievement_atr": float(group.max_achievement_atr.mean()),
                "reach_1_atr": float((group.max_achievement_atr >= 1.0).mean()),
                "reach_2_atr": float((group.max_achievement_atr >= 2.0).mean()),
                "reach_3_atr": float((group.max_achievement_atr >= 3.0).mean()),
                "reach_5_atr": float((group.max_achievement_atr >= 5.0).mean()),
                "p5_costed_pf": pnl["pf"],
                "p5_costed_mean_atr": pnl["mean"],
            }
        )
    return rows


def _gate_sweep(frame: pd.DataFrame) -> dict[str, dict]:
    results = {}
    for threshold in GATE_THRESHOLDS:
        selected = frame[frame.entry_rsi_mean >= threshold]
        pnl = metrics(selected, "pnl_cost_atr")
        results[f"{threshold:.1f}"] = {
            "threshold": threshold,
            "retained_trades": int(len(selected)),
            "retention": float(len(selected) / len(frame)),
            "mean_max_achievement_atr": float(selected.max_achievement_atr.mean()),
            "reach_2_atr": float((selected.max_achievement_atr >= 2.0).mean()),
            "p5_costed_metrics": pnl,
        }
    return results


def _analyze_period(frame: pd.DataFrame) -> dict:
    return {
        "correlation": _correlation(frame),
        "achievements": _achievement_table(frame),
        "deciles": _deciles(frame),
        "gates": _gate_sweep(frame),
    }


def main() -> None:
    frame = _load()
    periods = {
        "development_2015_2020": frame[(frame.era == "modern") & (frame.year <= 2020)],
        "recent_2021_2026": frame[(frame.era == "modern") & (frame.year >= 2021)],
        "modern_2015_2026": frame[frame.era == "modern"],
        "pre2015_holdout": frame[frame.era == "pre2015"],
        "all_panels": frame,
    }
    analyses = {name: _analyze_period(group) for name, group in periods.items()}
    analyses["by_panel"] = {
        name: {
            "correlation": _correlation(group),
            "achievements": _achievement_table(group),
        }
        for name, group in frame.groupby("panel_name")
    }
    analyses["by_side"] = {
        side: {
            period: _correlation(group[group.side == side])
            for period, group in periods.items()
        }
        for side in ("BUY", "SELL")
    }

    development_gates = analyses["development_2015_2020"]["gates"]
    eligible = [
        item for item in development_gates.values() if item["retention"] >= 0.20
    ]
    selected = max(
        eligible,
        key=lambda item: item["p5_costed_metrics"]["mean"],
    )["threshold"]
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "feature": "direction-aligned mean of 30 completed M15 RSI(14) observations immediately before H3 entry",
            "target": "maximum executable-close +0.5-ATR rung reached on stop-only path before 1.5-ATR stop",
            "achievement_levels_atr": ACHIEVEMENT_LEVELS,
            "gate_rule": "retain trades with entry RSI mean at or above threshold",
            "gate_selection": "highest 2015-2020 costed P5 mean ATR with at least 20% retention",
            "validation": "freeze selected threshold for 2021-2026 and pre-2015",
        },
        "selected_gate_on_development": selected,
        "analyses": analyses,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"selected development gate: entry RSI mean >= {selected:.1f}")
    for name in (
        "development_2015_2020",
        "recent_2021_2026",
        "modern_2015_2026",
        "pre2015_holdout",
        "all_panels",
    ):
        analysis = analyses[name]
        corr = analysis["correlation"]
        gate = analysis["gates"][f"{selected:.1f}"]
        print(
            f"{name}: n={corr['trades']} Pearson={corr['pearson_r']:+.4f} "
            f"Spearman={corr['spearman_r']:+.4f}; gate keeps={gate['retention']:.1%} "
            f"PF={gate['p5_costed_metrics']['pf']:.3f} "
            f"mean={gate['p5_costed_metrics']['mean']:+.3f}"
        )
    print("\nAll-panel ATR achievement AUC:")
    for level, value in analyses["all_panels"]["achievements"].items():
        print(
            f"  {level} ATR: rate={value['achievement_rate']:.1%} "
            f"AUC={value['entry_rsi_auc']:.3f} r={value['point_biserial_r']:+.3f}"
        )
    print(f"saved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
