"""Build and evaluate the research-only OANDA Profile 5 v2 feature schema."""

from __future__ import annotations

import argparse
import bisect
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.domain import OrderSide, Quote
from quantbrain.strategies.profile5 import (
    PROFILE5_HORIZON_H1_BARS,
    PROFILE5_STOP_ATR_MULTIPLE,
    PROFILE5_TARGET_ATR_MULTIPLE,
)
from quantbrain.strategies.profile5_v2 import (
    CROSS_CURRENCY_INSTRUMENTS,
    PROFILE5_V2_CROSS_FEATURE_NAMES,
    PROFILE5_V2_FEATURE_NAMES,
    PROFILE5_V2_SCHEMA,
    extract_cross_currency_features,
    extract_profile5_v2_features,
)
from research.oanda_profile5.pipeline import (
    credentials,
    download_series,
    read_candles,
    roc_auc,
    rfc3339,
    sha256,
    utc,
    write_candles,
)


FEATURES = list(PROFILE5_V2_FEATURE_NAMES)
DEFAULT_ROOT = Path("artifacts/oanda_profile5")
DATASET_NAME = "profile5_oanda_v2.csv.gz"
REPORT_NAME = "training_report_v2.json"
MODEL_NAME = "oanda_brain_trend_v2_research.json"
PREDICTIONS_NAME = "walk_forward_predictions_v2.csv.gz"
CROSS_DATASET_NAME = "profile5_oanda_v2_cross.csv.gz"
CROSS_REPORT_NAME = "training_report_v2_cross.json"
CROSS_MODEL_NAME = "oanda_brain_trend_v2_cross_research.json"
CROSS_PREDICTIONS_NAME = "walk_forward_predictions_v2_cross.csv.gz"
BREAK_EVEN_THRESHOLD = PROFILE5_STOP_ATR_MULTIPLE / (
    PROFILE5_STOP_ATR_MULTIPLE + PROFILE5_TARGET_ATR_MULTIPLE
)
XGB_PARAMS = {
    "n_estimators": 500,
    "learning_rate": 0.03,
    "max_depth": 2,
    "min_child_weight": 20,
    "gamma": 0.1,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
    "reg_lambda": 5.0,
    "early_stopping_rounds": 40,
    "eval_metric": "logloss",
    "random_state": 17,
    "n_jobs": 4,
}


def build(root: Path) -> None:
    source = pd.read_csv(root / "features" / "profile5_oanda.csv.gz", dtype={"signal_time": str, "decision_time": str})
    bid = read_candles(root / "raw" / "h1_bid.csv.gz")
    ask = read_candles(root / "raw" / "h1_ask.csv.gz")
    h4 = read_candles(root / "raw" / "h4_bid.csv.gz")
    bid_index = {item.time: index for index, item in enumerate(bid)}
    ask_index = {item.time: index for index, item in enumerate(ask)}
    h4_times = [utc(item.time) for item in h4]
    rows: list[dict[str, Any]] = []

    for row in source.itertuples(index=False):
        signal_index = bid_index[row.signal_time]
        decision_bid_index = bid_index[row.decision_time]
        decision_ask_index = ask_index[row.decision_time]
        current_h4_index = bisect.bisect_right(h4_times, utc(row.decision_time)) - 1
        if signal_index < 319 or current_h4_index < 100:
            continue
        side = OrderSide(row.side)
        quote = Quote(
            "EUR_USD",
            row.decision_time,
            bid[decision_bid_index].open,
            ask[decision_ask_index].open,
            True,
        )
        features = extract_profile5_v2_features(
            bid[signal_index - 319 : signal_index + 1],
            h4[max(0, current_h4_index - 320) : current_h4_index],
            quote,
            side,
        )
        outcome_offset = (
            int(row.outcome_bar) - 1
            if not pd.isna(row.outcome_bar)
            else PROFILE5_HORIZON_H1_BARS - 1
        )
        label_end_index = min(decision_bid_index + outcome_offset, len(bid) - 1)
        rows.append(
            {
                **features,
                "LABEL": int(row.LABEL),
                "signal_time": row.signal_time,
                "decision_time": row.decision_time,
                "label_end_time": bid[label_end_index].time,
                "side": row.side,
                "entry_price": float(row.entry_price),
                "barrier_atr": float(row.barrier_atr),
            }
        )

    frame = pd.DataFrame(rows).sort_values("signal_time")
    dataset = root / "features" / DATASET_NAME
    frame.to_csv(dataset, index=False, compression="gzip")
    manifest = {
        "schema_version": 2,
        "feature_schema": PROFILE5_V2_SCHEMA,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "source_dataset": "profile5_oanda.csv.gz",
        "rows": len(frame),
        "positive_rows": int(frame.LABEL.sum()),
        "feature_names": FEATURES,
        "feature_count": len(FEATURES),
        "causality_contract": "completed signal H1, completed H4, decision-time bid/ask only",
        "label_contract": "active-h1-spread",
        "dataset_sha256": sha256(dataset),
    }
    (root / "features" / "manifest_v2.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, indent=2))


def download_cross(root: Path, start: str, end: str) -> None:
    from quantbrain.brokers.oanda import OandaBroker

    broker = OandaBroker(credentials())
    start_time, end_time = utc(start), utc(end)
    for instrument in CROSS_CURRENCY_INSTRUMENTS:
        print(f"Downloading {instrument} H1 bid candles...")
        candles = download_series(broker, instrument, "H1", "B", start_time, end_time)
        path = root / "raw" / "cross" / f"{instrument.lower()}_h1_bid.csv.gz"
        write_candles(path, candles)
        print(f"  {len(candles):,} candles -> {path}")


def build_cross(root: Path) -> None:
    frame = pd.read_csv(root / "features" / DATASET_NAME, dtype={"signal_time": str})
    histories = {
        name: read_candles(root / "raw" / "cross" / f"{name.lower()}_h1_bid.csv.gz")
        for name in CROSS_CURRENCY_INSTRUMENTS
    }
    raw_manifest = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "price_component": "BID",
        "granularity": "H1",
        "series": {
            name: {
                "path": str(root / "raw" / "cross" / f"{name.lower()}_h1_bid.csv.gz"),
                "count": len(candles),
                "first": candles[0].time,
                "last": candles[-1].time,
                "sha256": sha256(root / "raw" / "cross" / f"{name.lower()}_h1_bid.csv.gz"),
            }
            for name, candles in histories.items()
        },
    }
    (root / "raw" / "cross" / "manifest.json").write_text(
        json.dumps(raw_manifest, indent=2) + "\n", encoding="utf-8"
    )
    indices = {
        name: {item.time: index for index, item in enumerate(candles)}
        for name, candles in histories.items()
    }
    rows: list[dict[str, Any]] = []
    skipped = 0
    for row in frame.itertuples(index=False):
        windows = {}
        for name in CROSS_CURRENCY_INSTRUMENTS:
            index = indices[name].get(row.signal_time)
            if index is None or index < 120:
                windows = {}
                break
            windows[name] = histories[name][index - 120 : index + 1]
        if not windows:
            skipped += 1
            continue
        rows.append(
            {
                **row._asdict(),
                **extract_cross_currency_features(windows, OrderSide(row.side)),
            }
        )
    output = pd.DataFrame(rows).sort_values("signal_time")
    dataset = root / "features" / CROSS_DATASET_NAME
    output.to_csv(dataset, index=False, compression="gzip")
    manifest = {
        "schema_version": 2,
        "feature_schema": f"{PROFILE5_V2_SCHEMA}+cross-v1",
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "rows": len(output),
        "skipped_unaligned_rows": skipped,
        "feature_names": [*FEATURES, *PROFILE5_V2_CROSS_FEATURE_NAMES],
        "cross_currency_instruments": list(CROSS_CURRENCY_INSTRUMENTS),
        "raw_manifest": str(root / "raw" / "cross" / "manifest.json"),
        "dataset_sha256": sha256(dataset),
    }
    (root / "features" / "manifest_v2_cross.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, indent=2))


def _split_for_early_stopping(training: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    validation_size = max(100, int(len(training) * 0.15))
    validation = training.iloc[-validation_size:]
    validation_start = validation.signal_time.iloc[0]
    fit = training[training.label_end_time < validation_start]
    if len(fit) < 200 or fit.LABEL.nunique() < 2 or validation.LABEL.nunique() < 2:
        raise ValueError("insufficient purged fit/validation observations")
    return fit, validation


def _fit_xgb(training: pd.DataFrame, feature_names: list[str]) -> Any:
    import xgboost as xgb

    fit, validation = _split_for_early_stopping(training)
    model = xgb.XGBClassifier(**XGB_PARAMS)
    model.fit(
        fit[feature_names],
        fit.LABEL,
        eval_set=[(validation[feature_names], validation.LABEL)],
        verbose=False,
    )
    return model


def _fit_logistic(training: pd.DataFrame, feature_names: list[str]) -> Any:
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import RobustScaler

    return make_pipeline(
        RobustScaler(),
        LogisticRegression(C=0.1, max_iter=2000, random_state=17),
    ).fit(training[feature_names], training.LABEL)


def _trade_metrics(probability: np.ndarray, labels: np.ndarray, threshold: float) -> dict[str, Any]:
    selected = probability >= threshold
    outcomes = labels[selected]
    wins = int(outcomes.sum())
    losses = int(len(outcomes) - wins)
    pnl = np.where(outcomes == 1, PROFILE5_TARGET_ATR_MULTIPLE, -PROFILE5_STOP_ATR_MULTIPLE)
    equity = np.cumsum(pnl)
    peak = np.maximum.accumulate(np.insert(equity, 0, 0.0))[1:] if len(equity) else np.array([])
    return {
        "trades": int(len(outcomes)),
        "wins": wins,
        "losses": losses,
        "win_rate": wins / len(outcomes) if len(outcomes) else 0.0,
        "profit_factor": (
            wins * PROFILE5_TARGET_ATR_MULTIPLE / (losses * PROFILE5_STOP_ATR_MULTIPLE)
            if losses
            else (99.9 if wins else 0.0)
        ),
        "net_atr_units": float(pnl.sum()) if len(pnl) else 0.0,
        "max_drawdown_atr_units": float(np.max(peak - equity)) if len(equity) else 0.0,
    }


def _prediction_metrics(probability: np.ndarray, labels: np.ndarray) -> dict[str, Any]:
    clipped = np.clip(probability, 1e-7, 1 - 1e-7)
    return {
        "roc_auc": roc_auc(clipped, labels),
        "log_loss": float(-np.mean(labels * np.log(clipped) + (1 - labels) * np.log(1 - clipped))),
        "brier_score": float(np.mean((clipped - labels) ** 2)),
        "threshold_break_even": _trade_metrics(clipped, labels, BREAK_EVEN_THRESHOLD),
        "threshold_0_50": _trade_metrics(clipped, labels, 0.5),
    }


def train(root: Path, first_test_year: int, use_cross: bool = False) -> None:
    dataset_name = CROSS_DATASET_NAME if use_cross else DATASET_NAME
    report_name = CROSS_REPORT_NAME if use_cross else REPORT_NAME
    model_name = CROSS_MODEL_NAME if use_cross else MODEL_NAME
    predictions_name = CROSS_PREDICTIONS_NAME if use_cross else PREDICTIONS_NAME
    feature_names = [*FEATURES, *PROFILE5_V2_CROSS_FEATURE_NAMES] if use_cross else FEATURES
    frame = pd.read_csv(root / "features" / dataset_name)
    for column in ("signal_time", "decision_time", "label_end_time"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    frame = frame.sort_values("signal_time").reset_index(drop=True)
    frame["year"] = frame.signal_time.dt.year
    predictions: list[pd.DataFrame] = []
    folds: list[dict[str, Any]] = []

    for year in sorted(int(value) for value in frame.year.unique() if value >= first_test_year):
        test = frame[frame.year == year]
        test_start = test.signal_time.min()
        training = frame[(frame.signal_time < test_start) & (frame.label_end_time < test_start)]
        if len(training) < 500 or len(test) < 10:
            continue
        xgb_model = _fit_xgb(training, feature_names)
        logistic_model = _fit_logistic(training, feature_names)
        xgb_probability = xgb_model.predict_proba(test[feature_names])[:, 1]
        logistic_probability = logistic_model.predict_proba(test[feature_names])[:, 1]
        constant_probability = np.full(len(test), training.LABEL.mean())
        labels = test.LABEL.to_numpy(dtype=int)
        fold = {
            "year": year,
            "training_rows_after_purge": len(training),
            "test_rows": len(test),
            "xgboost_best_iteration": int(xgb_model.best_iteration),
            "xgboost": _prediction_metrics(xgb_probability, labels),
            "logistic": _prediction_metrics(logistic_probability, labels),
            "constant": _prediction_metrics(constant_probability, labels),
        }
        folds.append(fold)
        predictions.append(
            pd.DataFrame(
                {
                    "signal_time": test.signal_time,
                    "year": year,
                    "LABEL": labels,
                    "xgboost_probability": xgb_probability,
                    "logistic_probability": logistic_probability,
                    "constant_probability": constant_probability,
                }
            )
        )
        print(
            f"{year}: XGB AUC={fold['xgboost']['roc_auc']:.3f} "
            f"PF={fold['xgboost']['threshold_break_even']['profit_factor']:.3f}; "
            f"logistic AUC={fold['logistic']['roc_auc']:.3f}"
        )

    combined = pd.concat(predictions, ignore_index=True)
    labels = combined.LABEL.to_numpy(dtype=int)
    aggregate = {
        name: _prediction_metrics(combined[f"{name}_probability"].to_numpy(), labels)
        for name in ("xgboost", "logistic", "constant")
    }
    xgb_trade = aggregate["xgboost"]["threshold_break_even"]
    profitable_years = sum(
        fold["xgboost"]["threshold_break_even"]["net_atr_units"] > 0 for fold in folds
    )
    passed = (
        aggregate["xgboost"]["roc_auc"] >= 0.53
        and xgb_trade["trades"] >= 300
        and xgb_trade["profit_factor"] >= 1.15
        and profitable_years >= max(1, len(folds) - 2)
    )

    final_model = _fit_xgb(frame, feature_names)
    model_path = root / "models" / model_name
    final_model.save_model(model_path)
    predictions_path = root / "reports" / predictions_name
    combined.to_csv(predictions_path, index=False, compression="gzip")
    report = {
        "schema_version": 2,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": "PASS_RESEARCH" if passed else "RESEARCH_ONLY",
        "deployment_config_changed": False,
        "feature_schema": f"{PROFILE5_V2_SCHEMA}+cross-v1" if use_cross else PROFILE5_V2_SCHEMA,
        "features": feature_names,
        "model": "shallow_xgboost_without_class_weight",
        "xgboost_parameters": XGB_PARAMS,
        "label": {
            "stop_r": PROFILE5_STOP_ATR_MULTIPLE,
            "target_r": PROFILE5_TARGET_ATR_MULTIPLE,
            "horizon_h1_bars": PROFILE5_HORIZON_H1_BARS,
            "break_even_probability_before_additional_costs": BREAK_EVEN_THRESHOLD,
        },
        "validation": {
            "method": "expanding annual walk-forward with label-window purge; chronological purged early stopping",
            "first_test_year": first_test_year,
            "folds": folds,
            "aggregate": aggregate,
            "profitable_xgboost_years": profitable_years,
        },
        "quality_gate": {
            "minimum_auc": 0.53,
            "minimum_trades": 300,
            "minimum_profit_factor": 1.15,
            "minimum_profitable_years": max(1, len(folds) - 2),
            "passed": passed,
        },
        "artifacts": {
            "dataset": str(root / "features" / DATASET_NAME),
            "dataset_sha256": sha256(root / "features" / DATASET_NAME),
            "model": str(model_path),
            "model_sha256": sha256(model_path),
            "predictions": str(predictions_path),
            "predictions_sha256": sha256(predictions_path),
        },
        "limitations": [
            "H1 candles cannot reveal the within-bar high/low sequence; ambiguous bars retain the conservative stop-first label.",
            "The first v2 iteration uses EUR/USD price, quote activity, spread, and calendar state only; cross-currency and macro-event features are deferred.",
            "Financing, slippage, latency, and rejected orders are not included.",
            "No model is promoted automatically; practice forward testing is mandatory after a research pass.",
        ],
    }
    report_path = root / "reports" / report_name
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "aggregate": aggregate, "report": str(report_path)}, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "train", "all", "download-cross", "build-cross", "train-cross"))
    parser.add_argument("--output", default=str(DEFAULT_ROOT))
    parser.add_argument("--first-test-year", type=int, default=2021)
    parser.add_argument("--start", default="2015-01-01T00:00:00Z")
    parser.add_argument("--end", default=rfc3339(datetime.now(timezone.utc)))
    args = parser.parse_args()
    root = Path(args.output)
    if args.command in {"build", "all"}:
        build(root)
    if args.command in {"train", "all"}:
        train(root, args.first_test_year)
    if args.command == "download-cross":
        download_cross(root, args.start, args.end)
    if args.command == "build-cross":
        build_cross(root)
    if args.command == "train-cross":
        train(root, args.first_test_year, use_cross=True)


if __name__ == "__main__":
    main()
