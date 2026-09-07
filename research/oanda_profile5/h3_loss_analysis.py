"""Diagnose repeatable entry-time and path patterns in OANDA Profile 5 H3 losses."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

from quantbrain.strategies.profile5 import (
    PROFILE5_STOP_ATR_MULTIPLE,
    PROFILE5_TARGET_ATR_MULTIPLE,
)
from research.oanda_profile5.h3_pipeline import HORIZON_M15_BARS
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/loss_analysis.json")
ENTRY_FEATURES = (
    "breakout_atr",
    "body_atr",
    "range_atr",
    "directional_close_location",
    "entry_gap_atr",
    "barrier_atr_h3",
    "band_width_atr",
    "band_expansion_atr",
    "directional_bb_mid_slope_3_atr",
    "atr_percentile_100",
    "atr_ratio_3",
    "directional_return_3_atr",
    "directional_return_8_atr",
    "efficiency_10",
    "volume_ratio_20",
)


def _profit_factor(frame: pd.DataFrame) -> float:
    wins = int(frame.LABEL.sum())
    losses = len(frame) - wins
    return float(
        wins * PROFILE5_TARGET_ATR_MULTIPLE / (losses * PROFILE5_STOP_ATR_MULTIPLE)
        if losses
        else (99.9 if wins else 0.0)
    )


def _auc_and_p(frame: pd.DataFrame, feature: str) -> tuple[float, float]:
    wins = frame.loc[frame.LABEL == 1, feature].astype(float)
    losses = frame.loc[frame.LABEL == 0, feature].astype(float)
    result = mannwhitneyu(wins, losses, alternative="two-sided")
    auc = float(mannwhitneyu(wins, losses, alternative="greater").statistic / (len(wins) * len(losses)))
    return auc, float(result.pvalue)


def _benjamini_hochberg(items: list[dict[str, Any]]) -> None:
    ordered = sorted(enumerate(items), key=lambda pair: pair[1]["p_value"])
    running = 1.0
    total = len(items)
    for reverse_rank, (original, item) in enumerate(reversed(ordered), 1):
        rank = total - reverse_rank + 1
        running = min(running, item["p_value"] * total / rank)
        items[original]["fdr_q_value"] = running


def _feature_audit(frame: pd.DataFrame) -> list[dict[str, Any]]:
    development = frame[frame.signal_time.dt.year <= 2020]
    recent = frame[frame.signal_time.dt.year >= 2021]
    results = []
    for feature in ENTRY_FEATURES:
        auc, p_value = _auc_and_p(frame, feature)
        dev_auc, _ = _auc_and_p(development, feature)
        recent_auc, _ = _auc_and_p(recent, feature)
        results.append(
            {
                "feature": feature,
                "winner_median": float(frame.loc[frame.LABEL == 1, feature].median()),
                "loss_median": float(frame.loc[frame.LABEL == 0, feature].median()),
                "auc_higher_value_predicts_win": auc,
                "development_auc": dev_auc,
                "recent_auc": recent_auc,
                "direction_stable": (dev_auc - 0.5) * (recent_auc - 0.5) > 0,
                "p_value": p_value,
            }
        )
    _benjamini_hochberg(results)
    for item in results:
        item["stable_material_pattern"] = bool(
            item["fdr_q_value"] <= 0.10
            and item["direction_stable"]
            and min(abs(item["development_auc"] - 0.5), abs(item["recent_auc"] - 0.5)) >= 0.02
        )
    return sorted(results, key=lambda item: abs(item["auc_higher_value_predicts_win"] - 0.5), reverse=True)


def _categorical(frame: pd.DataFrame, column: str) -> list[dict[str, Any]]:
    rows = []
    for value, group in frame.groupby(column):
        rows.append(
            {
                "value": str(value),
                "trades": len(group),
                "loss_rate": float(1.0 - group.LABEL.mean()),
                "implied_profit_factor": _profit_factor(group),
            }
        )
    return rows


def _simple_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    return {
        "trades": len(frame),
        "win_rate": float(frame.LABEL.mean()) if len(frame) else None,
        "implied_profit_factor": _profit_factor(frame),
    }


def _posthoc_hypothesis(frame: pd.DataFrame, mask: pd.Series) -> dict[str, Any]:
    selected = frame[mask]
    return {
        "all": _simple_metrics(selected),
        "development_2015_2020": _simple_metrics(selected[selected.signal_time.dt.year <= 2020]),
        "recent_2021_2026": _simple_metrics(selected[selected.signal_time.dt.year >= 2021]),
        "yearly": _categorical(selected, "year"),
    }


def _path_diagnostics(frame: pd.DataFrame, m15_bid: pd.DataFrame, m15_ask: pd.DataFrame) -> dict[str, Any]:
    common = m15_bid.index.intersection(m15_ask.index)
    bid, ask = m15_bid.loc[common], m15_ask.loc[common]
    positions = {timestamp: index for index, timestamp in enumerate(common)}
    bid_high, bid_low = bid.high.to_numpy(), bid.low.to_numpy()
    ask_high, ask_low = ask.high.to_numpy(), ask.low.to_numpy()
    path_rows = []
    for trade in frame.itertuples(index=False):
        start = positions[trade.decision_time]
        resolution = int(trade.resolution_m15_bars) if pd.notna(trade.resolution_m15_bars) else HORIZON_M15_BARS
        end = min(start + resolution, len(common))
        if trade.side == "BUY":
            favorable = (bid_high[start:end] - trade.entry_price) / trade.barrier_atr_h3
            adverse = (trade.entry_price - bid_low[start:end]) / trade.barrier_atr_h3
        else:
            favorable = (trade.entry_price - ask_low[start:end]) / trade.barrier_atr_h3
            adverse = (ask_high[start:end] - trade.entry_price) / trade.barrier_atr_h3
        path_rows.append(
            {
                "LABEL": trade.LABEL,
                "resolution_m15_bars": resolution,
                "mfe_atr": float(np.max(favorable)),
                "mae_atr": float(np.max(adverse)),
            }
        )
    paths = pd.DataFrame(path_rows)
    losses = paths[paths.LABEL == 0]
    wins = paths[paths.LABEL == 1]
    loss_clusters = {
        "immediate_false_breakout_mfe_below_0_25": int((losses.mfe_atr < 0.25).sum()),
        "partial_extension_mfe_0_25_to_1_0": int(((losses.mfe_atr >= 0.25) & (losses.mfe_atr < 1.0)).sum()),
        "advanced_then_reversed_mfe_1_0_to_1_5": int(((losses.mfe_atr >= 1.0) & (losses.mfe_atr < 1.5)).sum()),
        "near_target_then_reversed_mfe_at_least_1_5": int((losses.mfe_atr >= 1.5).sum()),
    }
    return {
        "winner_resolution_m15_bars": {
            "median": float(wins.resolution_m15_bars.median()),
            "p90": float(wins.resolution_m15_bars.quantile(0.90)),
        },
        "loss_resolution_m15_bars": {
            "median": float(losses.resolution_m15_bars.median()),
            "p90": float(losses.resolution_m15_bars.quantile(0.90)),
        },
        "loss_mfe_atr": {
            "median": float(losses.mfe_atr.median()),
            "p75": float(losses.mfe_atr.quantile(0.75)),
            "p90": float(losses.mfe_atr.quantile(0.90)),
        },
        "loss_clusters": {
            name: {"count": count, "fraction_of_losses": count / len(losses)}
            for name, count in loss_clusters.items()
        },
        "losses_stopped_within": {
            "3_hours": float((losses.resolution_m15_bars <= 12).mean()),
            "6_hours": float((losses.resolution_m15_bars <= 24).mean()),
            "12_hours": float((losses.resolution_m15_bars <= 48).mean()),
            "24_hours": float((losses.resolution_m15_bars <= 96).mean()),
        },
    }


def analyze(source: Path, dataset: Path, report_path: Path) -> dict[str, Any]:
    frame = pd.read_csv(dataset)
    for column in ("signal_time", "decision_time", "label_end_time"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    frame["year"] = frame.signal_time.dt.year
    frame["utc_hour"] = frame.signal_time.dt.hour
    frame["weekday"] = frame.signal_time.dt.day_name()
    feature_audit = _feature_audit(frame)
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "DIAGNOSTIC_NOT_ENTRY_RULE",
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(frame)},
        "population": {
            "wins": int(frame.LABEL.sum()),
            "losses": int((frame.LABEL == 0).sum()),
            "loss_rate": float((frame.LABEL == 0).mean()),
        },
        "entry_time_feature_audit": feature_audit,
        "stable_material_entry_features": [
            item["feature"] for item in feature_audit if item["stable_material_pattern"]
        ],
        "categorical": {
            "side": _categorical(frame, "side"),
            "utc_signal_hour": _categorical(frame, "utc_hour"),
            "weekday": _categorical(frame, "weekday"),
            "year": _categorical(frame, "year"),
        },
        "notable_posthoc_hypotheses_no_untouched_holdout": {
            "atr_percentile_at_least_0_75": _posthoc_hypothesis(
                frame, frame.atr_percentile_100 >= 0.75
            ),
            "atr_percentile_at_least_0_90": _posthoc_hypothesis(
                frame, frame.atr_percentile_100 >= 0.90
            ),
            "signal_hour_09_utc": _posthoc_hypothesis(frame, frame.utc_hour == 9),
        },
        "post_entry_path": _path_diagnostics(
            frame,
            _frame(source / "raw" / "m15_bid.csv.gz"),
            _frame(source / "raw" / "m15_ask.csv.gz"),
        ),
        "method": {
            "continuous_features": "winner-versus-loss Mann-Whitney AUC with Benjamini-Hochberg FDR",
            "stability": "same AUC direction in 2015-2020 and 2021-2026, at least 0.02 from random in each",
            "warning": "post-entry path patterns can inform exit research but cannot be used as entry-time features",
        },
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "stable_material_entry_features": report["stable_material_entry_features"],
        "top_entry_features": feature_audit[:8],
        "post_entry_path": report["post_entry_path"],
    }, indent=2))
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
