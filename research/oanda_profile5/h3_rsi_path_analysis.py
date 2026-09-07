"""Study whether rolling M15 RSI strength separates H3 winners from losses."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

from quantbrain.market.indicators import rsi
from research.oanda_profile5.h3_pipeline import HORIZON_M15_BARS
from research.oanda_profile5.pipeline import rfc3339, sha256
from research.oanda_profile5.timeframe_sweep import _frame


DEFAULT_SOURCE = Path("artifacts/oanda_profile5")
DEFAULT_DATASET = Path(
    "artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"
)
DEFAULT_REPORT = Path("artifacts/oanda_profile5_h3/reports/rsi_path_analysis.json")
RSI_PERIOD = 14
AVERAGE_WINDOW = 30
CHECKPOINTS = (30, 60, 96, 192)
RSI_BINS = (-np.inf, 40.0, 45.0, 50.0, 55.0, 60.0, np.inf)
RSI_LABELS = ("<40", "40-45", "45-50", "50-55", "55-60", ">=60")


def directional_rsi(value: float, side: str) -> float:
    """Map BUY and SELL momentum onto a common scale where high is favorable."""
    return float(value if side == "BUY" else 100.0 - value)


def _profit_factor(frame: pd.DataFrame) -> float | None:
    if frame.empty:
        return None
    wins = int(frame.LABEL.sum())
    losses = len(frame) - wins
    return float(wins * 2.0 / (losses * 1.5)) if losses else 99.9


def _summary(frame: pd.DataFrame) -> dict[str, Any]:
    if frame.empty:
        return {"trades": 0, "wins": 0, "win_rate": None, "implied_profit_factor": None}
    return {
        "trades": len(frame),
        "wins": int(frame.LABEL.sum()),
        "win_rate": float(frame.LABEL.mean()),
        "implied_profit_factor": _profit_factor(frame),
    }


def _separation(frame: pd.DataFrame) -> dict[str, Any]:
    winners = frame.loc[frame.LABEL == 1, "average_directional_rsi"]
    losses = frame.loc[frame.LABEL == 0, "average_directional_rsi"]
    if winners.empty or losses.empty:
        return {"winner_median": None, "loss_median": None, "auc": None, "p_value": None}
    two_sided = mannwhitneyu(winners, losses, alternative="two-sided")
    auc = mannwhitneyu(winners, losses, alternative="greater").statistic / (
        len(winners) * len(losses)
    )
    return {
        "winner_median": float(winners.median()),
        "loss_median": float(losses.median()),
        "winner_p25": float(winners.quantile(0.25)),
        "winner_p75": float(winners.quantile(0.75)),
        "loss_p25": float(losses.quantile(0.25)),
        "loss_p75": float(losses.quantile(0.75)),
        "auc_higher_rsi_predicts_win": float(auc),
        "p_value": float(two_sided.pvalue),
    }


def _thresholds(frame: pd.DataFrame) -> dict[str, Any]:
    return {
        "directional_rsi_at_least_60": _summary(frame[frame.average_directional_rsi >= 60.0]),
        "directional_rsi_55_to_60": _summary(
            frame[(frame.average_directional_rsi >= 55.0) & (frame.average_directional_rsi < 60.0)]
        ),
        "directional_rsi_50_to_55": _summary(
            frame[(frame.average_directional_rsi >= 50.0) & (frame.average_directional_rsi < 55.0)]
        ),
        "directional_rsi_below_50": _summary(frame[frame.average_directional_rsi < 50.0]),
    }


def _bins(frame: pd.DataFrame) -> list[dict[str, Any]]:
    assigned = pd.cut(
        frame.average_directional_rsi,
        bins=RSI_BINS,
        labels=RSI_LABELS,
        right=False,
    )
    return [
        {"range": label, **_summary(frame[assigned == label])}
        for label in RSI_LABELS
    ]


def _period_analysis(frame: pd.DataFrame) -> dict[str, Any]:
    return {
        "all": {"summary": _summary(frame), "separation": _separation(frame), "bins": _bins(frame)},
        "development_2015_2020": {
            "summary": _summary(frame[frame.year <= 2020]),
            "separation": _separation(frame[frame.year <= 2020]),
            "thresholds": _thresholds(frame[frame.year <= 2020]),
        },
        "recent_2021_2026": {
            "summary": _summary(frame[frame.year >= 2021]),
            "separation": _separation(frame[frame.year >= 2021]),
            "thresholds": _thresholds(frame[frame.year >= 2021]),
        },
        "by_side": {
            side: {
                "summary": _summary(frame[frame.side == side]),
                "separation": _separation(frame[frame.side == side]),
                "thresholds": _thresholds(frame[frame.side == side]),
            }
            for side in ("BUY", "SELL")
        },
    }


def analyze(source: Path, dataset: Path, report_path: Path) -> dict[str, Any]:
    candidates = pd.read_csv(dataset)
    candidates["decision_time"] = pd.to_datetime(candidates.decision_time, utc=True)
    candidates["year"] = pd.to_datetime(candidates.signal_time, utc=True).dt.year
    bid = _frame(source / "raw" / "m15_bid.csv.gz")
    rsi_values = pd.Series(rsi(bid.close.to_list(), RSI_PERIOD), index=bid.index, dtype=float)
    positions = {timestamp: index for index, timestamp in enumerate(bid.index)}

    checkpoint_rows: dict[int, list[dict[str, Any]]] = {value: [] for value in CHECKPOINTS}
    pre_resolution_rows: list[dict[str, Any]] = []
    for trade in candidates.itertuples(index=False):
        start = positions[trade.decision_time]
        resolution = (
            int(trade.resolution_m15_bars)
            if pd.notna(trade.resolution_m15_bars)
            else HORIZON_M15_BARS
        )
        base = {"LABEL": int(trade.LABEL), "year": int(trade.year), "side": trade.side}
        for checkpoint in CHECKPOINTS:
            # Strictly greater means the trade remains open after this completed bar.
            if resolution > checkpoint:
                values = rsi_values.iloc[start + checkpoint - AVERAGE_WINDOW : start + checkpoint]
                if values.notna().all():
                    average = float(values.mean())
                    checkpoint_rows[checkpoint].append(
                        {**base, "average_directional_rsi": directional_rsi(average, trade.side)}
                    )
        if resolution > AVERAGE_WINDOW:
            values = rsi_values.iloc[start + resolution - AVERAGE_WINDOW : start + resolution]
            if values.notna().all():
                average = float(values.mean())
                pre_resolution_rows.append(
                    {**base, "average_directional_rsi": directional_rsi(average, trade.side)}
                )

    checkpoint_frames = {
        checkpoint: pd.DataFrame(rows) for checkpoint, rows in checkpoint_rows.items()
    }
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "DESCRIPTIVE_RESEARCH_ONLY",
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(candidates)},
        "indicator": {
            "source": "OANDA M15 bid close",
            "rsi_period": RSI_PERIOD,
            "average_window_m15_bars": AVERAGE_WINDOW,
            "direction_alignment": "BUY uses RSI; SELL uses 100-RSI; higher is favorable",
        },
        "fixed_checkpoints": {
            str(checkpoint): _period_analysis(frame)
            for checkpoint, frame in checkpoint_frames.items()
        },
        "pre_resolution_characterization": _period_analysis(pd.DataFrame(pre_resolution_rows)),
        "limitations": [
            "Fixed-checkpoint populations contain only trades still open at that checkpoint.",
            "Pre-resolution values characterize paths but cannot define a causal exit time by themselves.",
            "Thresholds are descriptive and have not been selected or validated as trading rules.",
            "Repeated RSI observations are serially dependent.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {report_path}")
    for checkpoint, frame in checkpoint_frames.items():
        separation = _separation(frame)
        strong = _summary(frame[frame.average_directional_rsi >= 60.0])
        print(
            f"checkpoint={checkpoint}: n={len(frame)} "
            f"winner/loss median={separation['winner_median']:.2f}/{separation['loss_median']:.2f} "
            f"AUC={separation['auc_higher_rsi_predicts_win']:.3f}; "
            f"RSI>=60 n={strong['trades']} win={strong['win_rate']}"
        )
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
