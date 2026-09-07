"""Download, label, validate, and train the OANDA Profile 5 model.

The MetaTrader and OANDA models intentionally share rules and feature names,
but never share source data or trained artifacts.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import hashlib
import json
import math
import os
import subprocess
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd

from production.strategies.trend_following_engine import TrendFollowingEngine
from quantbrain.brokers.oanda import OandaBroker, OandaConfig
from quantbrain.domain import Candle, OrderSide, Quote
from quantbrain.market.indicators import METATRADER_INDICATOR_CONTRACT, bollinger_bands
from quantbrain.market.snapshots import QuantBrainSnapshotBuilder
from quantbrain.strategies.profile5 import (
    PROFILE5_BOLLINGER_DEVIATIONS,
    PROFILE5_BOLLINGER_PERIOD,
    PROFILE5_FEATURE_NAMES,
    PROFILE5_HORIZON_H1_BARS,
    PROFILE5_MODEL_THRESHOLD,
    PROFILE5_STOP_ATR_MULTIPLE,
    PROFILE5_TARGET_ATR_MULTIPLE,
    Profile5Config,
    Profile5QuantBrainStrategy,
)


FEATURES = list(PROFILE5_FEATURE_NAMES)
HYPERPARAMS = {
    "n_estimators": 1600,
    "learning_rate": 0.04989399746296521,
    "max_depth": 5,
    "min_child_weight": 4,
    "gamma": 0.032690916436887915,
    "subsample": 0.8172577172747882,
    "colsample_bytree": 0.9399381212536048,
    "early_stopping_rounds": 50,
}
TRAIN_CONFIG = {"primary_tf": 16385, "secondary_tf": 16388}
STOP_R = PROFILE5_STOP_ATR_MULTIPLE
TARGET_R = PROFILE5_TARGET_ATR_MULTIPLE
HORIZON_H1_BARS = PROFILE5_HORIZON_H1_BARS
MODEL_THRESHOLD = PROFILE5_MODEL_THRESHOLD
HISTORY_BARS = 1500
INDICATOR_CONTRACT = METATRADER_INDICATOR_CONTRACT
DEFAULT_ROOT = Path("artifacts/oanda_profile5")
ACTIVE_CONTRACT = "active-h1-spread"
H4_RESEARCH_CONTRACT = "active-h4-spread"
METATRADER_LEGACY_CONTRACT = "metatrader-legacy"


def artifact_names(label_contract: str) -> dict[str, str]:
    if label_contract == METATRADER_LEGACY_CONTRACT:
        return {
            "dataset": "profile5_oanda_metatrader_legacy.csv.gz",
            "feature_manifest": "manifest_metatrader_legacy.json",
            "model": "oanda_brain_trend_001_metatrader_legacy.json",
            "report": "training_report_metatrader_legacy.json",
        }
    if label_contract == H4_RESEARCH_CONTRACT:
        return {
            "dataset": "profile5_oanda_h4_research.csv.gz",
            "feature_manifest": "manifest_h4_research.json",
            "model": "oanda_brain_trend_001_h4_research.json",
            "report": "training_report_h4_research.json",
        }
    return {
        "dataset": "profile5_oanda.csv.gz",
        "feature_manifest": "manifest.json",
        "model": "oanda_brain_trend_001.json",
        "report": "training_report.json",
    }


def utc(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    # OANDA emits nanoseconds, while Python 3.10 accepts at most microseconds.
    if "." in normalized:
        prefix, fraction_and_zone = normalized.split(".", 1)
        fraction, zone = fraction_and_zone.split("+", 1)
        normalized = f"{prefix}.{fraction[:6]}+{zone}"
    parsed = datetime.fromisoformat(normalized)
    return parsed.astimezone(timezone.utc)


def rfc3339(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def credentials() -> OandaConfig:
    account_id = os.environ.get("OANDA_ACCOUNT_ID", "").strip()
    api_token = os.environ.get("OANDA_API_TOKEN", "").strip()
    environment = os.environ.get("OANDA_ENVIRONMENT", "practice").strip().lower()
    if not account_id or not api_token:
        raise RuntimeError("OANDA_ACCOUNT_ID and OANDA_API_TOKEN must be provided through the environment")
    return OandaConfig(account_id, api_token, environment=environment, allow_order_submission=False)


def download_series(
    broker: OandaBroker,
    instrument: str,
    granularity: str,
    price: str,
    start: datetime,
    end: datetime,
) -> list[Candle]:
    # Stay safely under the 5,000-candle maximum, including boundary candles.
    window = timedelta(days=180 if granularity == "H1" else 720)
    by_time: dict[str, Candle] = {}
    cursor = start
    while cursor < end:
        boundary = min(cursor + window, end)
        batch = broker.get_candles_between(
            instrument, granularity, rfc3339(cursor), rfc3339(boundary), price
        )
        for candle in batch:
            if candle.complete and start <= utc(candle.time) < end:
                by_time[candle.time] = candle
        cursor = boundary
        time.sleep(0.05)
    return [by_time[key] for key in sorted(by_time, key=utc)]


def write_candles(path: Path, candles: Sequence[Candle]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(asdict(candles[0]).keys()))
        writer.writeheader()
        for candle in candles:
            writer.writerow(asdict(candle))


def read_candles(path: Path) -> list[Candle]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        return [
            Candle(
                time=row["time"],
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row["volume"]),
                complete=row["complete"].lower() == "true",
            )
            for row in csv.DictReader(handle)
        ]


def download(args: argparse.Namespace) -> None:
    root = Path(args.output)
    start, end = utc(args.start), utc(args.end)
    broker = OandaBroker(credentials())
    specs = (("h1_bid", "H1", "B"), ("h1_ask", "H1", "A"), ("h4_bid", "H4", "B"))
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "broker": "OANDA",
        "environment": broker.config.environment,
        "instrument": args.instrument,
        "start": rfc3339(start),
        "end_exclusive": rfc3339(end),
        "series": {},
    }
    for name, granularity, price in specs:
        print(f"Downloading {name}...")
        candles = download_series(broker, args.instrument, granularity, price, start, end)
        if not candles:
            raise RuntimeError(f"No candles downloaded for {name}")
        path = root / "raw" / f"{name}.csv.gz"
        write_candles(path, candles)
        manifest["series"][name] = {
            "path": str(path),
            "granularity": granularity,
            "price": price,
            "count": len(candles),
            "first": candles[0].time,
            "last": candles[-1].time,
            "sha256": sha256(path),
        }
        print(f"  {len(candles):,} complete candles")
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def synthetic_candle(time_value: str, price: float) -> Candle:
    return Candle(time_value, price, price, price, price, 0.0, complete=False)


def aggregate_partial_h4(
    bucket_time: str,
    completed_h1: Sequence[Candle],
    current_open: float,
) -> Candle:
    prices = list(completed_h1)
    if prices:
        return Candle(
            bucket_time,
            prices[0].open,
            max(max(item.high for item in prices), current_open),
            min(min(item.low for item in prices), current_open),
            current_open,
            sum(item.volume for item in prices),
            complete=False,
        )
    return synthetic_candle(bucket_time, current_open)


def label_outcome(
    side: OrderSide,
    stop_loss: float,
    take_profit: float,
    future_bid: Sequence[Candle],
    future_ask: Sequence[Candle],
) -> tuple[int, int | None]:
    for offset, (bid, ask) in enumerate(zip(future_bid[:HORIZON_H1_BARS], future_ask[:HORIZON_H1_BARS]), 1):
        # A bar touching both barriers is conservatively counted as a loss.
        if side is OrderSide.BUY:
            if bid.low <= stop_loss:
                return 0, offset
            if bid.high >= take_profit:
                return 1, offset
        else:
            if ask.high >= stop_loss:
                return 0, offset
            if ask.low <= take_profit:
                return 1, offset
    return 0, None


def build_dataset(args: argparse.Namespace) -> None:
    root = Path(args.output)
    bid = read_candles(root / "raw" / "h1_bid.csv.gz")
    ask_by_time = {item.time: item for item in read_candles(root / "raw" / "h1_ask.csv.gz")}
    h4 = read_candles(root / "raw" / "h4_bid.csv.gz")
    aligned = [(item, ask_by_time[item.time]) for item in bid if item.time in ask_by_time]
    bid = [pair[0] for pair in aligned]
    ask = [pair[1] for pair in aligned]
    if len(bid) < HISTORY_BARS + HORIZON_H1_BARS:
        raise RuntimeError("Insufficient aligned H1 history")

    upper, _, lower = bollinger_bands(
        [item.close for item in bid],
        PROFILE5_BOLLINGER_PERIOD,
        PROFILE5_BOLLINGER_DEVIATIONS,
    )
    h4_times = [utc(item.time) for item in h4]
    bid_times = [utc(item.time) for item in bid]
    builder = QuantBrainSnapshotBuilder(output_bars=50)
    strategy = Profile5QuantBrainStrategy(Profile5Config(strategy_id="oanda_brain_trend_001"))
    extractor = TrendFollowingEngine(config=TRAIN_CONFIG)
    legacy_contract = args.label_contract == METATRADER_LEGACY_CONTRACT
    h4_contract = args.label_contract == H4_RESEARCH_CONTRACT
    rows: list[dict[str, Any]] = []
    candidates_seen = 0

    for index in range(HISTORY_BARS, len(bid) - HORIZON_H1_BARS - 1):
        signal = bid[index]
        if upper[index] is None or lower[index] is None:
            continue
        is_long = signal.open < upper[index] and signal.close > upper[index]
        is_short = signal.open > lower[index] and signal.close < lower[index]
        if not (is_long or is_short):
            continue
        candidates_seen += 1
        decision = bid[index + 1]
        decision_ask = ask[index + 1]
        h4_index = bisect.bisect_right(h4_times, utc(decision.time)) - 1
        if h4_index < HISTORY_BARS - 1:
            continue
        bucket_start = h4_times[h4_index]
        partial_start = bisect.bisect_left(bid_times, bucket_start)
        partial_h1 = bid[partial_start : index + 1]

        # Runtime requests 1,500 bars total, including the current incomplete bar.
        # Therefore each historical snapshot uses 1,499 completed bars plus one
        # synthetic decision-time bar, preserving training/inference parity.
        h1_input = bid[max(0, index + 1 - (HISTORY_BARS - 1)) : index + 1]
        h1_input = [*h1_input, synthetic_candle(decision.time, decision.open)]
        h4_input = h4[max(0, h4_index - (HISTORY_BARS - 1)) : h4_index]
        h4_input = [*h4_input, aggregate_partial_h4(h4[h4_index].time, partial_h1, decision.open)]
        if len(h1_input) < 260 or len(h4_input) < 260:
            continue
        try:
            h1_snapshot = builder.build(h1_input, "H1")
            h4_snapshot = builder.build(h4_input, "H4")
            quote = Quote(args.instrument, decision.time, decision.open, decision_ask.open, True)
            candidate = strategy.find_candidate(h1_snapshot, h4_snapshot, quote)
            if candidate is None:
                continue
            request = strategy.build_inference_request(candidate, h1_snapshot, h4_snapshot)["payload"]
            extracted = extractor.extract_features(request)
            if extracted is None:
                continue
            features, _, _, _ = extracted
            if any(name not in features or not math.isfinite(float(features[name])) for name in FEATURES):
                continue
            if h4_contract:
                barrier_atr = float(h4_snapshot["atr"][-1])
                if candidate.side is OrderSide.BUY:
                    stop_loss = candidate.signal_price - barrier_atr * STOP_R
                    take_profit = candidate.signal_price + barrier_atr * TARGET_R
                else:
                    stop_loss = candidate.signal_price + barrier_atr * STOP_R
                    take_profit = candidate.signal_price - barrier_atr * TARGET_R
                future_ask = ask[index + 1 :]
            else:
                # Both the active OANDA contract and the historical MetaTrader
                # comparison use the closed H1 signal-bar ATR.
                barrier_atr = float(h1_snapshot["atr"][-2])
                stop_loss = candidate.stop_loss
                take_profit = candidate.take_profit
                future_ask = bid[index + 1 :] if legacy_contract else ask[index + 1 :]
            label, outcome_bar = label_outcome(
                candidate.side,
                stop_loss,
                take_profit,
                bid[index + 1 :],
                future_ask,
            )
        except (IndexError, KeyError, ValueError, ZeroDivisionError):
            continue

        row = {name: float(features[name]) for name in FEATURES}
        row.update(
            {
                "LABEL": label,
                "signal_time": signal.time,
                "decision_time": decision.time,
                "side": candidate.side.value,
                "entry_price": candidate.signal_price,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "barrier_atr": barrier_atr,
                "outcome_bar": outcome_bar or "",
            }
        )
        rows.append(row)

    names = artifact_names(args.label_contract)
    dataset = root / "features" / names["dataset"]
    dataset.parent.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(rows).sort_values("signal_time")
    frame.to_csv(dataset, index=False, compression="gzip")
    summary = {
        "schema_version": 2,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "broker": "OANDA",
        "instrument": args.instrument,
        "label_contract": args.label_contract,
        "indicator_contract": INDICATOR_CONTRACT,
        "indicator_history_bars": HISTORY_BARS,
        "indicator_price": "BID",
        "entry_and_exit_prices": (
            "BUY enters ASK; SELL enters BID; both outcomes use BID chart candles"
            if legacy_contract
            else "BUY enters ASK/exits BID; SELL enters BID/exits ASK"
        ),
        "same_bar_policy": "STOP_FIRST",
        "stop_atr_multiple": STOP_R,
        "target_atr_multiple": TARGET_R,
        "atr_timeframe": "H4_CURRENT_PARTIAL" if h4_contract else "H1_CLOSED",
        "horizon_h1_bars": HORIZON_H1_BARS,
        "feature_names": FEATURES,
        "raw_candidates": candidates_seen,
        "usable_rows": len(frame),
        "positive_rows": int(frame["LABEL"].sum()),
        "dataset_sha256": sha256(dataset),
    }
    (root / "features" / names["feature_manifest"]).write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))


def recency_weights(dates: pd.Series, decay: float = 0.15) -> np.ndarray:
    lag_years = (dates.max() - dates).dt.days / 365.25
    values = np.maximum(np.exp(-decay * lag_years), 0.3)
    return np.asarray(values / values.mean())


def trade_metrics(probability: np.ndarray, labels: np.ndarray, threshold: float = MODEL_THRESHOLD) -> dict[str, Any]:
    selected = probability >= threshold
    outcomes = labels[selected]
    pnl = np.where(outcomes == 1, TARGET_R, -STOP_R).astype(float)
    wins = int(outcomes.sum())
    losses = int(len(outcomes) - wins)
    gross_profit = wins * TARGET_R
    gross_loss = losses * STOP_R
    equity = np.cumsum(pnl)
    peak = np.maximum.accumulate(np.insert(equity, 0, 0.0))[1:] if len(equity) else np.array([])
    max_drawdown = float(np.max(peak - equity)) if len(equity) else 0.0
    return {
        "candidates": int(len(labels)),
        "trades": int(len(outcomes)),
        "wins": wins,
        "losses": losses,
        "precision": wins / len(outcomes) if len(outcomes) else 0.0,
        "profit_factor": gross_profit / gross_loss if gross_loss else (99.9 if wins else 0.0),
        "net_atr_units": float(pnl.sum()) if len(pnl) else 0.0,
        "max_drawdown_atr_units": max_drawdown,
    }


def roc_auc(probability: np.ndarray, labels: np.ndarray) -> float | None:
    positives = int(labels.sum())
    negatives = int(len(labels) - positives)
    if not positives or not negatives:
        return None
    ranks = pd.Series(probability).rank(method="average").to_numpy()
    positive_rank_sum = float(ranks[labels == 1].sum())
    return (positive_rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


def fit_model(train: pd.DataFrame) -> Any:
    import xgboost as xgb

    validation_size = max(1, int(len(train) * 0.15))
    validation = train.iloc[-validation_size:]
    validation_start = validation.signal_time.iloc[0]
    fit = train[train.label_end_time < validation_start]
    if len(fit) < 200 or fit.LABEL.nunique() < 2 or validation.LABEL.nunique() < 2:
        raise ValueError("insufficient purged fit/validation observations")
    all_weights = recency_weights(pd.to_datetime(train.signal_time, utc=True))
    weights_by_index = pd.Series(all_weights, index=train.index)
    fit_weights = weights_by_index.loc[fit.index].to_numpy()
    validation_weights = weights_by_index.loc[validation.index].to_numpy()
    negatives, positives = int((fit.LABEL == 0).sum()), int((fit.LABEL == 1).sum())
    model = xgb.XGBClassifier(
        eval_metric="logloss",
        scale_pos_weight=negatives / positives if positives else 1.0,
        **HYPERPARAMS,
    )
    model.fit(
        fit[FEATURES],
        fit.LABEL,
        sample_weight=fit_weights,
        eval_set=[(validation[FEATURES], validation.LABEL)],
        sample_weight_eval_set=[validation_weights],
        verbose=False,
    )
    return model


def git_state() -> dict[str, Any]:
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], text=True).strip())
        return {"commit": commit, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "dirty": None}


def train(args: argparse.Namespace) -> None:
    root = Path(args.output)
    names = artifact_names(args.label_contract)
    dataset = root / "features" / names["dataset"]
    frame = pd.read_csv(dataset)
    frame["signal_time"] = pd.to_datetime(frame.signal_time, utc=True)
    frame["decision_time"] = pd.to_datetime(frame.decision_time, utc=True)
    frame["label_end_time"] = frame.decision_time + pd.to_timedelta(HORIZON_H1_BARS, unit="h")
    frame = frame.sort_values("signal_time").reset_index(drop=True)
    frame["year"] = frame.signal_time.dt.year
    years = sorted(int(year) for year in frame.year.unique())
    first_test = max(args.first_test_year, years[0] + 2)
    folds: list[dict[str, Any]] = []
    all_probabilities: list[float] = []
    all_labels: list[int] = []

    for year in years:
        if year < first_test:
            continue
        testing = frame[frame.year == year]
        if testing.empty:
            continue
        test_start = testing.signal_time.min()
        training = frame[(frame.signal_time < test_start) & (frame.label_end_time < test_start)]
        if len(training) < 200 or len(testing) < 10 or training.LABEL.nunique() < 2:
            continue
        model = fit_model(training)
        probability = model.predict_proba(testing[FEATURES])[:, 1]
        metrics = trade_metrics(probability, testing.LABEL.to_numpy(), MODEL_THRESHOLD)
        metrics["year"] = year
        metrics["training_rows_after_purge"] = len(training)
        folds.append(metrics)
        all_probabilities.extend(probability.tolist())
        all_labels.extend(testing.LABEL.astype(int).tolist())
        print(
            f"{year}: trades={metrics['trades']} win={metrics['precision']:.1%} "
            f"PF={metrics['profit_factor']:.2f} netATR={metrics['net_atr_units']:.1f}"
        )

    probability_array = np.asarray(all_probabilities)
    label_array = np.asarray(all_labels)
    aggregate = trade_metrics(probability_array, label_array, MODEL_THRESHOLD)
    aggregate["roc_auc"] = roc_auc(probability_array, label_array)
    threshold_sensitivity = {
        str(threshold): trade_metrics(probability_array, label_array, threshold)
        for threshold in (0.5, 0.6, 0.7, 0.8)
    }
    candidate_baseline = trade_metrics(np.ones(len(label_array)), label_array, MODEL_THRESHOLD)
    catastrophic_years = [item["year"] for item in folds if item["trades"] >= 10 and item["profit_factor"] < 0.8]
    passed = bool(folds) and aggregate["trades"] >= 100 and aggregate["profit_factor"] >= 1.15 and not catastrophic_years

    # Train a research artifact on all available data. Deployment remains gated.
    final_model = fit_model(frame)
    research_model = root / "models" / names["model"]
    research_model.parent.mkdir(parents=True, exist_ok=True)
    final_model.save_model(research_model)
    report = {
        "schema_version": 2,
        "created_at": rfc3339(datetime.now(timezone.utc)),
        "status": (
            "PASS_RESEARCH_COMPARISON"
            if passed and args.label_contract == METATRADER_LEGACY_CONTRACT
            else ("PASS" if passed else "RESEARCH_ONLY")
        ),
        "deployment_config_changed": False,
        "broker": "OANDA",
        "strategy_id": "oanda_brain_trend_001",
        "instrument": args.instrument,
        "label_contract": args.label_contract,
        "indicator_contract": INDICATOR_CONTRACT,
        "indicator_history_bars": HISTORY_BARS,
        "threshold": MODEL_THRESHOLD,
        "features": FEATURES,
        "hyperparameters": HYPERPARAMS,
        "label": {"stop_r": STOP_R, "target_r": TARGET_R, "horizon_h1_bars": HORIZON_H1_BARS},
        "dataset": {"path": str(dataset), "sha256": sha256(dataset), "rows": len(frame)},
        "walk_forward": {
            "method": "expanding annual walk-forward with 48-hour label-window purge and purged chronological early stopping",
            "first_test_year": first_test,
            "folds": folds,
            "aggregate": aggregate,
            "candidate_baseline": candidate_baseline,
            "threshold_sensitivity_diagnostic_only": threshold_sensitivity,
        },
        "quality_gate": {
            "minimum_trades": 100,
            "minimum_profit_factor": 1.15,
            "minimum_year_profit_factor": 0.8,
            "catastrophic_years": catastrophic_years,
        },
        "model": {"path": str(research_model), "sha256": sha256(research_model)},
        "source": git_state(),
        "limitations": [
            "Historical candle bars do not reveal the sequence of high and low within a bar; ambiguous bars are labeled as losses.",
            "Spread is represented by OANDA bid/ask candles, but financing, slippage, latency, and rejected orders are not modeled.",
            "A passed backtest is not evidence of future profitability; practice forward testing is required before enabling orders.",
        ],
    }
    if args.label_contract == METATRADER_LEGACY_CONTRACT:
        report["limitations"].insert(
            0,
            "This comparison reproduces the legacy MetaTrader H1-ATR/single-candle labeling contract; active OANDA execution uses H1 ATR with bid/ask-aware exits.",
        )
        report["walk_forward"]["legacy_reported_profit_factor"] = (
            aggregate["profit_factor"] * STOP_R
        )
    report_path = root / "reports" / names["report"]
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "aggregate": aggregate, "model": str(research_model)}, indent=2))


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("command", choices=("download", "build", "train", "all"))
    result.add_argument("--instrument", default="EUR_USD")
    result.add_argument("--start", default="2015-01-01T00:00:00Z")
    result.add_argument("--end", default=rfc3339(datetime.now(timezone.utc)))
    result.add_argument("--output", default=str(DEFAULT_ROOT))
    result.add_argument("--first-test-year", type=int, default=2021)
    result.add_argument(
        "--label-contract",
        choices=(ACTIVE_CONTRACT, H4_RESEARCH_CONTRACT, METATRADER_LEGACY_CONTRACT),
        default=ACTIVE_CONTRACT,
        help="Outcome-label contract; metatrader-legacy exists for controlled comparison only",
    )
    return result


def main() -> None:
    args = parser().parse_args()
    if args.command in {"download", "all"}:
        download(args)
    if args.command in {"build", "all"}:
        build_dataset(args)
    if args.command in {"train", "all"}:
        train(args)


if __name__ == "__main__":
    main()
