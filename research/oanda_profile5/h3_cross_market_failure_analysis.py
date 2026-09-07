"""Diagnose why the frozen H3 rule does not generalize across FX majors."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

from research.oanda_profile5.h3_portfolio_cost_validation import _metrics_for_column
from research.oanda_profile5.h3_replication_panel import PANEL, load_instrument
from research.oanda_profile5.pipeline import rfc3339, sha256


DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/cross_market_failure_analysis.json"
)
FEATURES = (
    "breakout_atr",
    "body_atr",
    "range_atr",
    "directional_close_location",
    "entry_gap_atr",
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
MARKETS = {
    "EUR_USD": {
        "source": Path("artifacts/oanda_profile5"),
        "dataset": Path("artifacts/oanda_profile5_h3/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.0001,
        "selection_history": "strategy development market",
    },
    "USD_JPY": {
        "source": Path("artifacts/oanda_profile5_usdjpy"),
        "dataset": Path("artifacts/oanda_profile5_h3_usdjpy/features/profile5_oanda_h3_candidates.csv.gz"),
        "pip_size": 0.01,
        "selection_history": "previously inspected positive replication",
    },
    **{
        instrument: {**config, "selection_history": "preregistered panel"}
        for instrument, config in PANEL.items()
    },
}


def auc_higher_predicts_win(values: pd.Series, wins: pd.Series) -> float:
    clean = pd.DataFrame({"value": values, "win": wins}).dropna()
    positive = clean.loc[clean.win, "value"]
    negative = clean.loc[~clean.win, "value"]
    if not len(positive) or not len(negative):
        raise ValueError("both winning and losing observations are required")
    return float(
        mannwhitneyu(positive, negative, alternative="greater").statistic
        / (len(positive) * len(negative))
    )


def _load_market(instrument: str, config: dict[str, Any]) -> pd.DataFrame:
    dataset = Path(config["dataset"])
    trades = load_instrument(
        instrument,
        Path(config["source"]),
        dataset,
        float(config["pip_size"]),
    )
    candidates = pd.read_csv(dataset, usecols=["decision_time", *FEATURES])
    candidates["decision_time"] = pd.to_datetime(candidates.decision_time, utc=True)
    merged = trades.merge(
        candidates,
        on="decision_time",
        how="left",
        validate="one_to_one",
    )
    if merged[list(FEATURES)].isna().any().any():
        raise ValueError(f"missing diagnostic feature after merge for {instrument}")
    merged["win"] = merged.pnl_panel_atr > 0
    merged["selection_history"] = config["selection_history"]
    return merged


def _feature_report(all_trades: pd.DataFrame, feature: str) -> dict[str, Any]:
    per_market = {
        instrument: auc_higher_predicts_win(group[feature], group.win)
        for instrument, group in all_trades.groupby("instrument", sort=True)
    }
    aucs = np.asarray(list(per_market.values()), dtype=float)
    development = all_trades[all_trades.year <= 2020]
    recent = all_trades[all_trades.year >= 2021]
    dev_auc = auc_higher_predicts_win(development[feature], development.win)
    recent_auc = auc_higher_predicts_win(recent[feature], recent.win)
    positive_markets = int((aucs > 0.5).sum())
    negative_markets = int((aucs < 0.5).sum())
    direction = "higher" if np.median(aucs) >= 0.5 else "lower"
    consistent_markets = max(positive_markets, negative_markets)
    time_consistent = (dev_auc - 0.5) * (recent_auc - 0.5) > 0
    stable_candidate = bool(
        consistent_markets >= 6
        and time_consistent
        and abs(float(np.median(aucs)) - 0.5) >= 0.03
    )
    return {
        "per_market_auc_higher_predicts_win": per_market,
        "median_market_auc": float(np.median(aucs)),
        "minimum_market_auc": float(aucs.min()),
        "maximum_market_auc": float(aucs.max()),
        "pooled_development_auc": dev_auc,
        "pooled_recent_auc": recent_auc,
        "dominant_direction": direction,
        "markets_in_dominant_direction": consistent_markets,
        "time_direction_consistent": bool(time_consistent),
        "stable_univariate_candidate": stable_candidate,
    }


def _side_report(trades: pd.DataFrame) -> dict[str, Any]:
    return {
        side: {
            "all": _metrics_for_column(group, "pnl_panel_atr"),
            "recent": _metrics_for_column(
                group[group.year >= 2021], "pnl_panel_atr"
            ),
        }
        for side, group in trades.groupby("side", sort=True)
    }


def _exploratory_body_gate(trades: pd.DataFrame) -> dict[str, Any]:
    development = trades[trades.year <= 2020]
    threshold = float(development.body_atr.median())
    selected = trades[trades.body_atr <= threshold]
    recent = selected[selected.year >= 2021]
    return {
        "status": "RETROSPECTIVE_DIAGNOSTIC_NOT_VALIDATION",
        "rule": "body_atr <= pooled 2015-2020 median",
        "threshold": threshold,
        "all": _metrics_for_column(selected, "pnl_panel_atr"),
        "recent": _metrics_for_column(recent, "pnl_panel_atr"),
        "recent_by_market": {
            instrument: _metrics_for_column(group, "pnl_panel_atr")
            for instrument, group in recent.groupby("instrument", sort=True)
        },
        "caveat": (
            "This conditions the already accepted one-position trade stream; "
            "an executable gate would permit some previously skipped signals "
            "and requires a full resimulation under a new strategy version."
        ),
    }


def analyze(report_path: Path) -> dict[str, Any]:
    by_market = {
        instrument: _load_market(instrument, config)
        for instrument, config in MARKETS.items()
    }
    all_trades = pd.concat(by_market.values(), ignore_index=True)
    features = {
        feature: _feature_report(all_trades, feature) for feature in FEATURES
    }
    stable = [
        feature
        for feature, result in features.items()
        if result["stable_univariate_candidate"]
    ]
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "DIAGNOSTIC_ONLY",
        "question": (
            "Do existing entry diagnostics contain a directionally stable, "
            "cross-market and cross-time predictor of profitable uncapped exits?"
        ),
        "markets": {
            instrument: {
                "selection_history": MARKETS[instrument]["selection_history"],
                "trades": len(trades),
                "dataset": str(MARKETS[instrument]["dataset"]),
                "dataset_sha256": sha256(Path(MARKETS[instrument]["dataset"])),
                "by_side": _side_report(trades),
            }
            for instrument, trades in by_market.items()
        },
        "feature_diagnostics": features,
        "stable_univariate_candidates": stable,
        "exploratory_body_gate": _exploratory_body_gate(all_trades),
        "decision": (
            "Existing diagnostics do not provide a stable cross-market entry gate."
            if not stable
            else "Candidates exist for preregistered multivariate walk-forward testing; none is production-approved."
        ),
        "method": {
            "outcome": "positive ATR P&L after embedded spread and 0.10 pip slippage per side",
            "statistic": "Mann-Whitney rank AUC; 0.5 is no univariate ordering",
            "stable_candidate_rule": (
                "same direction in at least six of seven markets, same pooled "
                "direction in 2015-2020 and 2021-2026, and median market AUC "
                "at least 0.03 away from 0.5"
            ),
        },
        "limitations": [
            "All seven markets are now inspected; this is diagnosis, not an untouched validation.",
            "Univariate AUC cannot detect interactions or establish causality.",
            "Multiple features are inspected, so apparent candidates require a new frozen multivariate protocol.",
            "Financing is excluded from the common-market outcome.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"stable univariate candidates: {stable or 'none'}")
    ranked = sorted(
        features.items(),
        key=lambda item: abs(item[1]["median_market_auc"] - 0.5),
        reverse=True,
    )
    for feature, result in ranked[:5]:
        print(
            f"{feature}: median AUC={result['median_market_auc']:.3f}, "
            f"direction={result['dominant_direction']} "
            f"markets={result['markets_in_dominant_direction']}/7, "
            f"dev={result['pooled_development_auc']:.3f}, "
            f"recent={result['pooled_recent_auc']:.3f}"
        )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    analyze(Path(args.report))


if __name__ == "__main__":
    main()
