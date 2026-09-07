"""Test an instrument-blind pooled entry gate on the uncapped H3 outcome."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from research.oanda_profile5.h3_cross_market_failure_analysis import FEATURES, MARKETS
from research.oanda_profile5.h3_portfolio_cost_validation import (
    _metrics_for_column,
    _year_block_bootstrap,
    select_with_concurrency_cap,
)
from research.oanda_profile5.h3_replication_panel import load_instrument
from research.oanda_profile5.pipeline import rfc3339, sha256


DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/pooled_entry_gate.json"
)
MODEL_FEATURES = (*FEATURES, "side_buy")
CANDIDATE_C = (0.01, 0.10, 1.00)
CANDIDATE_THRESHOLDS = (0.40, 0.42, 0.44, 0.46, 0.48)
MINIMUM_SELECTION_TRADES = 150


def _load_market(instrument: str, config: Mapping[str, Any]) -> pd.DataFrame:
    dataset = Path(config["dataset"])
    trades = load_instrument(
        instrument,
        Path(config["source"]),
        dataset,
        float(config["pip_size"]),
        concurrency_cap=None,
    )
    candidates = pd.read_csv(dataset, usecols=["decision_time", *FEATURES])
    candidates["decision_time"] = pd.to_datetime(candidates.decision_time, utc=True)
    merged = trades.merge(candidates, on="decision_time", validate="one_to_one")
    merged["side_buy"] = (merged.side == "BUY").astype(float)
    merged["win"] = (merged.pnl_panel_atr > 0).astype(int)
    if not np.isfinite(merged[list(MODEL_FEATURES)].to_numpy(dtype=float)).all():
        raise ValueError(f"non-finite model feature for {instrument}")
    return merged


def _model(c_value: float) -> Pipeline:
    return Pipeline(
        [
            ("scale", StandardScaler()),
            (
                "logistic",
                LogisticRegression(
                    C=c_value,
                    penalty="l2",
                    solver="lbfgs",
                    max_iter=2_000,
                    random_state=20260907,
                ),
            ),
        ]
    )


def _equal_market_weights(frame: pd.DataFrame) -> np.ndarray:
    counts = frame.groupby("instrument").instrument.transform("count")
    return (len(frame) / frame.instrument.nunique() / counts).to_numpy(dtype=float)


def _fit(frame: pd.DataFrame, c_value: float) -> Pipeline:
    model = _model(c_value)
    model.fit(
        frame[list(MODEL_FEATURES)],
        frame.win,
        logistic__sample_weight=_equal_market_weights(frame),
    )
    return model


def _select(
    by_market: Mapping[str, pd.DataFrame],
    model: Pipeline,
    threshold: float,
    start: str,
    end: str,
) -> pd.DataFrame:
    start_time = pd.Timestamp(start)
    end_time = pd.Timestamp(end)
    selected = []
    for instrument, trades in by_market.items():
        period = trades[
            (trades.decision_time >= start_time) & (trades.decision_time < end_time)
        ].copy()
        if not len(period):
            continue
        period["entry_probability"] = model.predict_proba(
            period[list(MODEL_FEATURES)]
        )[:, 1]
        eligible = period[period.entry_probability >= threshold]
        accepted = select_with_concurrency_cap(eligible, 1)
        selected.append(accepted)
    if not selected:
        return pd.DataFrame()
    return pd.concat(selected, ignore_index=True).sort_values(
        ["release_time", "decision_time"]
    )


def _metrics(trades: pd.DataFrame) -> dict[str, Any]:
    if not len(trades):
        return {"trades": 0, "profit_factor": None, "net_atr_units": 0.0}
    return _metrics_for_column(trades, "pnl_panel_atr")


def _period_report(trades: pd.DataFrame) -> dict[str, Any]:
    return {
        "combined": _metrics(trades),
        "by_market": {
            instrument: _metrics(group)
            for instrument, group in trades.groupby("instrument", sort=True)
        },
        "yearly": {
            str(year): _metrics(group)
            for year, group in trades.groupby("year", sort=True)
        },
    }


def _fit_period(
    by_market: Mapping[str, pd.DataFrame], before: str
) -> pd.DataFrame:
    cutoff = pd.Timestamp(before)
    # Unbounded outcomes are purged if the position was not released before
    # the next evaluation period begins.
    return pd.concat(
        [
            frame[
                (frame.decision_time < cutoff) & (frame.release_time < cutoff)
            ]
            for frame in by_market.values()
        ],
        ignore_index=True,
    )


def analyze(report_path: Path) -> dict[str, Any]:
    by_market = {
        instrument: _load_market(instrument, config)
        for instrument, config in MARKETS.items()
    }
    selection_train = _fit_period(by_market, "2019-01-01T00:00:00Z")
    grid = []
    for c_value in CANDIDATE_C:
        model = _fit(selection_train, c_value)
        for threshold in CANDIDATE_THRESHOLDS:
            validation = _select(
                by_market,
                model,
                threshold,
                "2019-01-01T00:00:00Z",
                "2021-01-01T00:00:00Z",
            )
            metrics = _metrics(validation)
            grid.append(
                {
                    "c": c_value,
                    "threshold": threshold,
                    "metrics": metrics,
                    "eligible_for_selection": metrics["trades"] >= MINIMUM_SELECTION_TRADES,
                }
            )
    eligible = [item for item in grid if item["eligible_for_selection"]]
    if not eligible:
        raise RuntimeError("no development-selection candidate has enough trades")
    chosen = max(
        eligible,
        key=lambda item: (
            item["metrics"]["net_atr_units"],
            item["metrics"]["profit_factor"],
            item["metrics"]["trades"],
        ),
    )

    final_train = _fit_period(by_market, "2021-01-01T00:00:00Z")
    final_model = _fit(final_train, float(chosen["c"]))
    test = _select(
        by_market,
        final_model,
        float(chosen["threshold"]),
        "2021-01-01T00:00:00Z",
        "2027-01-01T00:00:00Z",
    )
    test_report = _period_report(test)
    test_metrics = test_report["combined"]
    test_passed = bool(
        test_metrics["trades"] >= 1_500
        and test_metrics["profit_factor"] >= 1.05
        and test_metrics["net_atr_units"] > 0
    )

    logistic = final_model.named_steps["logistic"]
    scaler = final_model.named_steps["scale"]
    standardized_coefficients = {
        feature: float(coefficient)
        for feature, coefficient in zip(MODEL_FEATURES, logistic.coef_[0])
    }
    report = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "FAILED" if not test_passed else "RESEARCH_PASS",
        "strategy_version": "oanda-profile5-h3-pooled-gate-research-v1",
        "model": {
            "type": "instrument-blind L2 logistic regression",
            "features": list(MODEL_FEATURES),
            "market_weighting": "equal total training weight per instrument",
            "candidate_c": list(CANDIDATE_C),
            "candidate_probability_thresholds": list(CANDIDATE_THRESHOLDS),
            "standardized_coefficients": standardized_coefficients,
            "scaler_mean": {
                feature: float(value)
                for feature, value in zip(MODEL_FEATURES, scaler.mean_)
            },
            "scaler_scale": {
                feature: float(value)
                for feature, value in zip(MODEL_FEATURES, scaler.scale_)
            },
        },
        "selection": {
            "training": "2015-2018; outcomes must release before 2019",
            "validation": "2019-2020",
            "objective": "maximum validation net ATR, then PF and trade count",
            "minimum_validation_trades": MINIMUM_SELECTION_TRADES,
            "full_grid": grid,
            "chosen": chosen,
        },
        "chronological_test": {
            "training": "2015-2020; outcomes must release before 2021",
            "test": "2021-2026",
            **test_report,
            "minimum_test_trades": 1_500,
            "minimum_test_pf": 1.05,
            "passed": test_passed,
        },
        "datasets": {
            instrument: {
                "path": str(config["dataset"]),
                "sha256": sha256(Path(config["dataset"])),
            }
            for instrument, config in MARKETS.items()
        },
        "cost_model": {
            "spread": "embedded bid/ask",
            "slippage_pips_per_side": 0.10,
            "financing": "excluded, favorable to the candidate",
        },
        "limitations": [
            "The 2021-2026 period was inspected by earlier diagnostics, so this is chronological testing but not a pristine holdout.",
            "Hyperparameters are selected on only two validation years.",
            "No instrument identity is supplied, but correlated FX markets reduce effective sample independence.",
            "A research pass would require a new version and untouched forward shadow run before any order route.",
        ],
        "deployment_changed": False,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"chosen C={chosen['c']} threshold={chosen['threshold']:.2f}; "
        f"test trades={test_metrics['trades']} PF={test_metrics['profit_factor']:.3f} "
        f"net={test_metrics['net_atr_units']:.1f}; status={report['status']}"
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
