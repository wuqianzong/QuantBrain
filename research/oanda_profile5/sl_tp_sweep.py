"""Walk-forward sweep of Profile 5 ATR stop-loss and take-profit distances.

The sweep re-labels the existing OANDA feature dataset from the stored bid/ask
candles and retrains the classifier for every risk pair.  It never changes the
runtime strategy configuration or promotes a model.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd

from quantbrain.domain import OrderSide
from research.oanda_profile5.pipeline import (
    FEATURES,
    HISTORY_BARS,
    MODEL_THRESHOLD,
    fit_model,
    read_candles,
    roc_auc,
)


DEFAULT_ROOT = Path("artifacts/oanda_profile5")


def parse_grid(value: str) -> list[float]:
    values = sorted({float(item.strip()) for item in value.split(",") if item.strip()})
    if not values or any(item <= 0 for item in values):
        raise argparse.ArgumentTypeError("grid values must be positive numbers")
    return values


def relabel(
    frame: pd.DataFrame,
    bid: Sequence[Any],
    ask: Sequence[Any],
    stop_r: float,
    target_r: float,
    horizon: int,
) -> np.ndarray:
    bid_index = {item.time: index for index, item in enumerate(bid)}
    ask_index = {item.time: index for index, item in enumerate(ask)}
    labels: list[int] = []

    for row in frame.itertuples(index=False):
        start_bid = bid_index[row.decision_time]
        start_ask = ask_index[row.decision_time]
        side = OrderSide(row.side)
        if side is OrderSide.BUY:
            stop = row.entry_price - stop_r * row.barrier_atr
            target = row.entry_price + target_r * row.barrier_atr
        else:
            stop = row.entry_price + stop_r * row.barrier_atr
            target = row.entry_price - target_r * row.barrier_atr

        outcome = 0
        for offset in range(horizon):
            if start_bid + offset >= len(bid) or start_ask + offset >= len(ask):
                break
            bid_bar = bid[start_bid + offset]
            ask_bar = ask[start_ask + offset]
            if side is OrderSide.BUY:
                if bid_bar.low <= stop:
                    break
                if bid_bar.high >= target:
                    outcome = 1
                    break
            else:
                if ask_bar.high >= stop:
                    break
                if ask_bar.low <= target:
                    outcome = 1
                    break
        labels.append(outcome)
    return np.asarray(labels, dtype=int)


def metrics(probability: np.ndarray, labels: np.ndarray, stop_r: float, target_r: float) -> dict[str, Any]:
    outcomes = labels[probability >= MODEL_THRESHOLD]
    wins = int(outcomes.sum())
    losses = int(len(outcomes) - wins)
    pnl = np.where(outcomes == 1, target_r, -stop_r).astype(float)
    equity = np.cumsum(pnl)
    peak = np.maximum.accumulate(np.insert(equity, 0, 0.0))[1:] if len(equity) else np.array([])
    return {
        "trades": int(len(outcomes)),
        "wins": wins,
        "losses": losses,
        "win_rate": wins / len(outcomes) if len(outcomes) else 0.0,
        "profit_factor": (wins * target_r / (losses * stop_r)) if losses else (99.9 if wins else 0.0),
        "net_atr_units": float(pnl.sum()),
        "max_drawdown_atr_units": float(np.max(peak - equity)) if len(equity) else 0.0,
    }


def evaluate(frame: pd.DataFrame, stop_r: float, target_r: float, first_test_year: int) -> dict[str, Any]:
    folds: list[dict[str, Any]] = []
    probabilities: list[np.ndarray] = []
    labels: list[np.ndarray] = []
    for year in sorted(frame.year.unique()):
        if year < first_test_year:
            continue
        training = frame[frame.year < year]
        testing = frame[frame.year == year]
        if len(training) < 200 or len(testing) < 10 or training.LABEL.nunique() < 2:
            continue
        model = fit_model(training)
        probability = model.predict_proba(testing[FEATURES])[:, 1]
        fold = metrics(probability, testing.LABEL.to_numpy(), stop_r, target_r)
        fold["year"] = int(year)
        folds.append(fold)
        probabilities.append(probability)
        labels.append(testing.LABEL.to_numpy())

    probability = np.concatenate(probabilities)
    outcome = np.concatenate(labels)
    aggregate = metrics(probability, outcome, stop_r, target_r)
    aggregate["roc_auc"] = roc_auc(probability, outcome)
    return {"stop_r": stop_r, "target_r": target_r, "folds": folds, "aggregate": aggregate}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(DEFAULT_ROOT))
    parser.add_argument("--stops", type=parse_grid, default=parse_grid("0.75,1,1.25,1.5,2,2.5"))
    parser.add_argument("--targets", type=parse_grid, default=parse_grid("1,1.5,2,2.5,3"))
    parser.add_argument("--horizon", type=int, default=48)
    parser.add_argument("--first-test-year", type=int, default=2021)
    parser.add_argument("--selection-end-year", type=int, default=2025)
    parser.add_argument("--report-stem", default="sl_tp_sweep")
    args = parser.parse_args()

    root = Path(args.output)
    frame = pd.read_csv(root / "features" / "profile5_oanda.csv.gz")
    frame["signal_time"] = pd.to_datetime(frame.signal_time, utc=True)
    frame = frame.sort_values("signal_time").reset_index(drop=True)
    frame["year"] = frame.signal_time.dt.year
    bid = read_candles(root / "raw" / "h1_bid.csv.gz")
    ask = read_candles(root / "raw" / "h1_ask.csv.gz")

    results: list[dict[str, Any]] = []
    for stop_r in args.stops:
        for target_r in args.targets:
            candidate = frame.copy()
            candidate["LABEL"] = relabel(candidate, bid, ask, stop_r, target_r, args.horizon)
            result = evaluate(candidate, stop_r, target_r, args.first_test_year)
            selection_folds = [fold for fold in result["folds"] if fold["year"] <= args.selection_end_year]
            selection_trades = sum(fold["trades"] for fold in selection_folds)
            selection_wins = sum(fold["wins"] for fold in selection_folds)
            selection_losses = sum(fold["losses"] for fold in selection_folds)
            result["selection"] = {
                "through_year": args.selection_end_year,
                "trades": selection_trades,
                "wins": selection_wins,
                "losses": selection_losses,
                "profit_factor": (
                    selection_wins * target_r / (selection_losses * stop_r)
                    if selection_losses
                    else (99.9 if selection_wins else 0.0)
                ),
                "net_atr_units": selection_wins * target_r - selection_losses * stop_r,
                "profitable_years": sum(fold["net_atr_units"] > 0 for fold in selection_folds),
                "tested_years": len(selection_folds),
            }
            results.append(result)
            print(
                f"SL={stop_r:g} TP={target_r:g} "
                f"trades={selection_trades} PF={result['selection']['profit_factor']:.3f} "
                f"net={result['selection']['net_atr_units']:.1f} "
                f"years={result['selection']['profitable_years']}/{result['selection']['tested_years']}"
            )

    ranked = sorted(
        results,
        key=lambda item: (
            item["selection"]["profit_factor"] if item["selection"]["trades"] >= 100 else -1,
            item["selection"]["net_atr_units"],
        ),
        reverse=True,
    )
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "purpose": "research-only SL/TP sweep; no runtime configuration changed",
        "data_contract": "OANDA H1 bid indicators; bid/ask-aware entries and exits; stop-first ambiguous bars",
        "model_threshold": MODEL_THRESHOLD,
        "horizon_h1_bars": args.horizon,
        "first_test_year": args.first_test_year,
        "selection_end_year": args.selection_end_year,
        "warmup_bars": HISTORY_BARS,
        "ranking_rule": "selection profit factor, minimum 100 selected trades; net ATR tie-break",
        "results": ranked,
    }
    report_path = root / "reports" / f"{args.report_stem}.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    pd.json_normalize(ranked).drop(columns=["folds"]).to_csv(
        root / "reports" / f"{args.report_stem}.csv", index=False
    )
    print(f"Saved {report_path}")


if __name__ == "__main__":
    main()
