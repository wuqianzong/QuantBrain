"""Compare legacy and OANDA training implementations on identical MT5 records."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xgboost as xgb

from research.oanda_profile5 import pipeline


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = ROOT / "research/P5/AI_Training_Data_P5.jsonl"
DEFAULT_REPORT = ROOT / "artifacts/oanda_profile5/reports/metatrader_dataset_training_parity.json"


def load_legacy_trainer() -> Any:
    production = str(ROOT / "production")
    if production not in sys.path:
        sys.path.insert(0, production)
    path = ROOT / "research/P5/train_trend_following_engine.py"
    spec = importlib.util.spec_from_file_location("legacy_profile5_trainer", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load legacy trainer: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fit_legacy_reference(module: Any, train: pd.DataFrame) -> Any:
    features = train[module.FEATURE_WHITELIST]
    labels = train["LABEL"]
    dates = train["raw_date"]
    weights = module.calculate_institutional_weights(dates)
    validation_size = int(len(features) * 0.15)
    split = len(features) - validation_size
    fit_x, validation_x = features.iloc[:split], features.iloc[split:]
    fit_y, validation_y = labels.iloc[:split], labels.iloc[split:]
    fit_w, validation_w = weights.iloc[:split], weights.iloc[split:]
    negatives = int((fit_y == 0).sum())
    positives = int((fit_y == 1).sum())
    model = xgb.XGBClassifier(
        eval_metric="logloss",
        scale_pos_weight=negatives / positives if positives else 1.0,
        **module.HYPERPARAMS,
    )
    model.fit(
        fit_x,
        fit_y,
        sample_weight=fit_w,
        eval_set=[(validation_x, validation_y)],
        sample_weight_eval_set=[validation_w],
        verbose=False,
    )
    return model


def metrics(probability: np.ndarray, labels: np.ndarray, loss_r: float) -> dict[str, Any]:
    selected = probability >= pipeline.MODEL_THRESHOLD
    outcomes = labels[selected]
    wins = int(outcomes.sum())
    losses = int(len(outcomes) - wins)
    return {
        "candidates": int(len(labels)),
        "trades": int(len(outcomes)),
        "wins": wins,
        "losses": losses,
        "win_rate": wins / len(outcomes) if len(outcomes) else 0.0,
        "profit_factor": (
            wins * pipeline.TARGET_R / (losses * loss_r)
            if losses
            else (99.9 if wins else 0.0)
        ),
        "net_atr_units": float(wins * pipeline.TARGET_R - losses * loss_r),
    }


def run(input_path: Path, report_path: Path) -> dict[str, Any]:
    legacy = load_legacy_trainer()
    legacy.FILE_PATH = str(input_path)
    frame = legacy.load_and_engineer_data().reset_index(drop=True)
    if frame.empty:
        raise RuntimeError("No usable MetaTrader training records")
    if legacy.FEATURE_WHITELIST != pipeline.FEATURES:
        raise RuntimeError("Feature schemas differ before training")
    if legacy.HYPERPARAMS != pipeline.HYPERPARAMS:
        raise RuntimeError("Hyperparameters differ before training")

    oanda_frame = frame.rename(columns={"raw_date": "signal_time"})
    folds: list[dict[str, Any]] = []
    all_probabilities: list[float] = []
    all_labels: list[int] = []
    maximum_difference = 0.0
    verdict_mismatches = 0

    for year in sorted(int(value) for value in frame.Year.unique() if value >= 2021):
        legacy_train = frame[frame.Year < year]
        legacy_test = frame[frame.Year == year]
        if legacy_test.empty:
            continue
        oanda_train = oanda_frame[oanda_frame.Year < year]
        legacy_model = fit_legacy_reference(legacy, legacy_train)
        oanda_model = pipeline.fit_model(oanda_train)
        test_x = legacy_test[pipeline.FEATURES]
        legacy_probability = legacy_model.predict_proba(test_x)[:, 1]
        oanda_probability = oanda_model.predict_proba(test_x)[:, 1]
        difference = float(np.max(np.abs(legacy_probability - oanda_probability)))
        mismatches = int(
            np.sum(
                (legacy_probability >= pipeline.MODEL_THRESHOLD)
                != (oanda_probability >= pipeline.MODEL_THRESHOLD)
            )
        )
        maximum_difference = max(maximum_difference, difference)
        verdict_mismatches += mismatches
        labels = legacy_test.LABEL.to_numpy(dtype=int)
        all_probabilities.extend(oanda_probability.tolist())
        all_labels.extend(labels.tolist())
        folds.append(
            {
                "test_year": year,
                "training_years": [int(legacy_train.Year.min()), int(legacy_train.Year.max())],
                "training_rows": int(len(legacy_train)),
                "test_rows": int(len(legacy_test)),
                "maximum_probability_difference": difference,
                "verdict_mismatches": mismatches,
                "actual_1_5r_accounting": metrics(oanda_probability, labels, 1.5),
                "legacy_1_0r_accounting": metrics(oanda_probability, labels, 1.0),
            }
        )

    probability = np.asarray(all_probabilities)
    labels = np.asarray(all_labels)
    result = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "purpose": "training implementation parity on identical MetaTrader records",
        "input": str(input_path),
        "usable_rows": int(len(frame)),
        "date_range": [str(frame.raw_date.min()), str(frame.raw_date.max())],
        "feature_schema_equal": True,
        "hyperparameters_equal": True,
        "maximum_probability_difference": maximum_difference,
        "total_verdict_mismatches": verdict_mismatches,
        "prediction_parity": maximum_difference <= 1e-12 and verdict_mismatches == 0,
        "folds": folds,
        "aggregate": {
            "actual_1_5r_accounting": metrics(probability, labels, 1.5),
            "legacy_1_0r_accounting": metrics(probability, labels, 1.0),
        },
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    result = run(args.input.resolve(), args.report.resolve())
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
