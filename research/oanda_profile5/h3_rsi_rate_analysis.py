"""Test whether one-bar directional RSI rate adds information to P5 exits."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_context_gate_experiment import MODERN, PANEL, PRE, metrics
from research.oanda_profile5.h3_context_gate_panel import INSTRUMENTS
from research.oanda_profile5.h3_exit_policy_experiment import load_rungs, load_trades, replay
from research.oanda_profile5.timeframe_sweep import _frame


ROOT = Path(__file__).resolve().parents[2]
REPORT = (
    ROOT
    / "artifacts"
    / "oanda_profile5_h3_context_gate"
    / "reports"
    / "rsi_rate_analysis.json"
)


def _attach_rate(rungs: pd.DataFrame) -> pd.DataFrame:
    pieces: list[pd.DataFrame] = []
    for name in MODERN + PRE:
        selected = rungs[rungs.panel_name == name].copy()
        panel = pd.read_csv(
            PANEL / f"panel_{name}.csv.gz",
            usecols=["signal_time", "decision_time"],
            parse_dates=["signal_time", "decision_time"],
        ).drop_duplicates("signal_time")
        selected = selected.merge(panel, on="signal_time", how="left", validate="many_to_one")
        bid = _frame(ROOT / INSTRUMENTS[name][0] / "raw" / "m15_bid.csv.gz")
        values = np.asarray(
            [np.nan if value is None else value for value in rsi(bid.close.to_list(), 14)],
            dtype=float,
        )
        starts = bid.index.get_indexer(selected.decision_time)
        positions = starts + selected.bars.to_numpy(int) - 1
        if (starts < 0).any() or (positions >= len(values)).any() or (positions < 1).any():
            raise ValueError(f"{name}: invalid RSI checkpoint alignment")
        current = values[positions]
        previous = values[positions - 1]
        is_buy = selected.side.to_numpy() == "BUY"
        directional_current = np.where(is_buy, current, 100.0 - current)
        directional_previous = np.where(is_buy, previous, 100.0 - previous)
        selected["rsi_directional_current"] = directional_current
        selected["rsi_directional_previous"] = directional_previous
        selected["rsi_rate"] = directional_current / directional_previous
        selected["rsi_change"] = directional_current - directional_previous
        pieces.append(selected.drop(columns=["decision_time"]))
        print(f"prepared {name}: {len(selected):,} checkpoints", flush=True)
    result = pd.concat(pieces, ignore_index=True)
    if not np.isfinite(result[["rsi_rate", "rsi_change"]].to_numpy()).all():
        raise ValueError("non-finite directional RSI rate")
    return result


def _periods(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {
        "development_2015_2020": frame[(frame.era == "modern") & (frame.year <= 2020)],
        "recent_2021_2026": frame[(frame.era == "modern") & (frame.year >= 2021)],
        "modern_2015_2026": frame[frame.era == "modern"],
        "pre2015_holdout": frame[frame.era == "pre2015"],
    }


def _predictive_summary(frame: pd.DataFrame) -> dict:
    continuation = frame.next_rung_reached.astype(int).to_numpy()
    result = {"trades": int(len(frame)), "continuation_rate": float(continuation.mean())}
    for feature in ("rsi_rate", "rsi_change", "rsi_mean"):
        values = frame[feature].to_numpy(float)
        result[feature] = {
            "continuation_auc": float(roc_auc_score(continuation, values)),
            "pearson_r": float(pearsonr(values, continuation).statistic),
            "spearman_r": float(spearmanr(values, continuation).statistic),
        }
    falling = frame.rsi_rate < 1.0
    result["falling_ratio"] = {
        "rate": float(falling.mean()),
        "continuation_when_falling": float(frame.loc[falling, "next_rung_reached"].mean()),
        "continuation_when_rising_or_flat": float(frame.loc[~falling, "next_rung_reached"].mean()),
    }
    return result


def _chronological_models(rungs: pd.DataFrame) -> dict:
    development = rungs[(rungs.era == "modern") & (rungs.year <= 2020)]
    evaluations = {
        "development_2015_2020": development,
        "recent_2021_2026": rungs[(rungs.era == "modern") & (rungs.year >= 2021)],
        "pre2015_holdout": rungs[rungs.era == "pre2015"],
        "first_checkpoint": rungs[rungs.rung == 1],
    }
    feature_sets = {
        "mean_only": ["rsi_mean"],
        "rate_only": ["rsi_rate"],
        "mean_plus_rate": ["rsi_mean", "rsi_rate"],
        "mean_plus_change": ["rsi_mean", "rsi_change"],
    }
    result = {}
    for label, features in feature_sets.items():
        model = make_pipeline(
            StandardScaler(), LogisticRegression(C=0.1, max_iter=2000)
        ).fit(development[features], development.next_rung_reached)
        result[label] = {
            name: float(
                roc_auc_score(
                    frame.next_rung_reached,
                    model.predict_proba(frame[features])[:, 1],
                )
            )
            for name, frame in evaluations.items()
        }
    return result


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


def _paired_by_period(compared: pd.DataFrame, baseline: pd.DataFrame) -> dict:
    joined = baseline[["trade_id", "era", "year", "pnl_mean_exit_cost"]].rename(
        columns={"pnl_mean_exit_cost": "baseline"}
    ).merge(
        compared[["trade_id", "pnl_rate_confirmed_cost"]].rename(
            columns={"pnl_rate_confirmed_cost": "compared"}
        ),
        on="trade_id",
        validate="one_to_one",
    )
    result = {
        name: _paired_effect(group.compared, group.baseline)
        for name, group in _periods(joined).items()
    }
    result["all_panels"] = _paired_effect(joined.compared, joined.baseline)
    return result


def main() -> None:
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)].copy()
    rungs = _attach_rate(rungs)
    predictive = {
        name: _predictive_summary(group)
        for name, group in {
            **_periods(rungs),
            "all_panels": rungs,
            "first_checkpoint": rungs[rungs.rung == 1],
        }.items()
    }
    models = _chronological_models(rungs)

    baseline_flag = rungs.rsi_rejected == 1
    confirmed_flag = baseline_flag & (rungs.rsi_rate < 1.0)
    baseline = replay(rungs, trades, baseline_flag, "mean_exit")
    confirmed = replay(rungs, trades, confirmed_flag, "rate_confirmed")
    for frame in (baseline, confirmed):
        frame["panel_name"] = frame.trade_id.str.split("|", n=1).str[0]
        frame.sort_values("trade_id", inplace=True)
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "RESEARCH_ONLY",
        "design": {
            "rate": "current directional M15 RSI divided by previous directional M15 RSI",
            "directional_short": "(100-current raw RSI)/(100-previous raw RSI)",
            "prediction_target": "reach another +0.5-ATR rung before the 1.5-ATR stop",
            "confirmation_policy": "existing RSI-mean rejection AND directional RSI rate below 1",
        },
        "predictive_summary": predictive,
        "chronological_logistic_auc": models,
        "exit_policies": {
            "mean_exit": _summaries(baseline, "pnl_mean_exit_cost"),
            "rate_confirmed": _summaries(confirmed, "pnl_rate_confirmed_cost"),
            "rate_confirmed_paired_vs_mean": _paired_by_period(confirmed, baseline),
        },
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for name, summary in predictive.items():
        print(
            f"{name}: rate AUC={summary['rsi_rate']['continuation_auc']:.3f} "
            f"change AUC={summary['rsi_change']['continuation_auc']:.3f}; "
            f"continue falling={summary['falling_ratio']['continuation_when_falling']:.1%} "
            f"rising={summary['falling_ratio']['continuation_when_rising_or_flat']:.1%}"
        )
    print("\nchronological model AUC", models)
    print("\nrate-confirmed minus mean exit")
    for name, value in report["exit_policies"]["rate_confirmed_paired_vs_mean"].items():
        print(
            f"  {name}: net={value['net_atr']:+.1f} mean={value['mean_atr']:+.4f} "
            f"t={value['t_statistic']:+.2f} changed={value['changed_trades']}"
        )
    print(f"saved {REPORT}", flush=True)


if __name__ == "__main__":
    main()
