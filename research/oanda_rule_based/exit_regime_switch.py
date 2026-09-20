"""ATR-progress regime switch between the original rule-managed exit and the
statistical (P5-style) RSI-mean exit, on the frozen P1/P2 EUR/USD entry
cohort (2015-2026).

Two switch orders are tested, each swept over a set of ATR thresholds:

- "rule_first": while unrealized profit is below the threshold, the position
  is managed by the original dynamic exit family (protective-stop tightening
  and profit-target extension); once profit reaches the threshold, control
  hands off to the statistical exit (initial-stop safety net plus a one-sided
  Student-t test on the latest 30 M15 directional RSI values at each newly
  crossed +0.5 ATR checkpoint).
- "stat_first": the reverse -- the statistical exit governs below the
  threshold and the rule family governs at or above it.

The regime is re-evaluated on every bar from the current unrealized profit in
entry-H4-ATR units, so it can flip back and forth if price oscillates around
the threshold. The rule family's internal state (its trailing track) is only
advanced while it is the governing regime; it is frozen, not reset, while the
statistical exit governs. This is a documented simplification, not a claim
that a real deployment would behave identically bar-for-bar.

Run: python -m research.oanda_rule_based.exit_regime_switch
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, rsi
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily, ExitFamilyContext, ManagedPosition, SellProfitTrack, UptrendExitFamily,
)
from research.oanda_profile5.h3_rsi_exit import reject_rsi_strength
from research.oanda_profile5.timeframe_sweep import _frame, aggregate
from research.oanda_rule_based.backtest import HistoricalSnapshots, _h4_indices, _latest_closed, _prepare_scope, _scope_name

ROOT = Path("artifacts/oanda_rule_based")
OUT = Path("artifacts/oanda_rule_based_exit_switch")
UNITS = 1_000.0
PIP_SIZE = 0.0001
SLIPPAGE_PIPS_PER_SIDE = 0.1
RSI_WINDOW = 30
RSI_NULL = 60.0
ALPHA = 0.05
CHECKPOINT_ATR = 0.5

ERAS = {
    "eurusd_2015_2019": dict(
        m5=Path("artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw"),
        m15=Path("artifacts/oanda_profile5/raw/m15_bid.csv.gz"),
        h4=Path("artifacts/oanda_profile5/raw/h4_bid.csv.gz"),
        cohort=Path("artifacts/oanda_rule_based_oos/reports/exit_overlay_study/baseline_eurusd_2015_2019.csv.gz"),
        start="2015-04-01", end="2019-01-01",
    ),
    "eurusd_2019_2026": dict(
        m5=Path("artifacts/oanda_rule_based/raw"),
        m15=Path("artifacts/oanda_profile5/raw/m15_bid.csv.gz"),
        h4=Path("artifacts/oanda_profile5/raw/h4_bid.csv.gz"),
        cohort=Path("artifacts/oanda_rule_based/trades/backtest_2020_2025.csv.gz"),
        start="2019-01-01", end="2026-09-04",
    ),
}


@dataclass
class Active:
    cohort_id: int
    profile: int
    side: OrderSide
    entry_time: pd.Timestamp
    entry_price: float
    entry_h4_index: int
    entry_h4_atr: float
    stop_loss: float
    take_profit: float
    initial_risk_usd: float
    track: SellProfitTrack = field(default_factory=SellProfitTrack)
    next_checkpoint: int = 1
    last_m15_index: int = -1


def _load_cohort(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    frame["entry_time"] = pd.to_datetime(frame.entry_time, utc=True)
    if "initial_risk_usd" not in frame.columns:
        frame["initial_risk_usd"] = (frame.net_usd / frame.net_r).abs()
    frame = frame.sort_values("entry_time").reset_index(drop=True)
    frame["cohort_id"] = range(len(frame))
    return frame[["cohort_id", "profile", "side", "entry_time", "entry_price", "initial_risk_usd", "net_r"]]


def simulate_era(era_cfg: dict, cohort: pd.DataFrame, threshold_atr: float, order: str, signal: str = "progress") -> pd.DataFrame:
    m5_dir = era_cfg["m5"]
    bid, ask = _frame(m5_dir / "m5_bid.csv.gz"), _frame(m5_dir / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(era_cfg["m15"])
    m30 = aggregate(m15, 30)
    h4 = _frame(era_cfg["h4"])
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    start, end = pd.Timestamp(era_cfg["start"], tz="UTC"), pd.Timestamp(era_cfg["end"], tz="UTC")
    warmup = start - pd.Timedelta(days=400)
    bid, ask = bid[(bid.index >= warmup) & (bid.index < end)], ask[(ask.index >= warmup) & (ask.index < end)]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15, m30, h4 = (f[(f.index >= warmup) & (f.index < end)] for f in (m15, m30, h4))
    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15, "M15"),
        "M30": HistoricalSnapshots(m30, "M30"),
        "H4": HistoricalSnapshots(h4, "H4"),
    }
    _prepare_scope(series["M30"])
    rsi_values = np.array([np.nan if x is None else float(x) for x in rsi(m15.close.astype(float).tolist(), 14)])
    h4_atr_values = np.array([
        np.nan if x is None else float(x)
        for x in atr(h4.high.astype(float).tolist(), h4.low.astype(float).tolist(), h4.close.astype(float).tolist(), 14)
    ])
    slip = SLIPPAGE_PIPS_PER_SIDE * PIP_SIZE
    first = max(260, int(common.searchsorted(start, side="left")))
    by_time = {t: g for t, g in cohort.groupby("entry_time", sort=False)}
    active: list[Active] = []
    results: list[dict[str, Any]] = []

    def activate(row: Any, timestamp: pd.Timestamp, current_h4: int, entry_atr: float) -> Active:
        side = OrderSide.BUY if row.side == "BUY" else OrderSide.SELL
        risk_price = float(row.initial_risk_usd) / UNITS
        entry_price = float(row.entry_price)
        stop = entry_price - risk_price if side is OrderSide.BUY else entry_price + risk_price
        target_dist = 0.05 if row.profile == 1 else 0.02
        take_profit = entry_price + target_dist if side is OrderSide.BUY else entry_price - target_dist
        return Active(int(row.cohort_id), int(row.profile), side, timestamp, entry_price,
                      current_h4, entry_atr, stop, take_profit, float(row.initial_risk_usd))

    def close(position: Active, timestamp: pd.Timestamp, price: float, reason: str) -> None:
        direction = 1.0 if position.side is OrderSide.BUY else -1.0
        net_usd = direction * (price - position.entry_price) * UNITS
        results.append({
            "cohort_id": position.cohort_id, "profile": position.profile, "side": position.side.value,
            "entry_time": position.entry_time, "exit_time": timestamp,
            "switch_r": net_usd / position.initial_risk_usd, "exit_reason": reason,
        })

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        if timestamp >= end:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        m30_index = _latest_closed(m30.index, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        if min(m15_index, m30_index, h4_index) < 259 or not math.isfinite(rsi_values[m15_index]):
            continue
        scope_name = _scope_name(series["M30"], m30_index)
        bid_bar, ask_bar = bid.iloc[base_index], ask.iloc[base_index]
        new_rows = by_time.get(timestamp)

        if new_rows is not None:
            active.extend(activate(r, timestamp, current_h4, h4_atr_values[h4_index]) for r in new_rows.itertuples(index=False) if r.profile == 2)

        exit_context = None
        survivors: list[Active] = []
        for position in active:
            is_buy = position.side is OrderSide.BUY
            direction = 1.0 if is_buy else -1.0
            executable = float(bid_bar.close if is_buy else ask_bar.close)
            progress_atr = direction * (executable - position.entry_price) / position.entry_h4_atr
            if signal == "progress":
                gate_value = progress_atr
            else:  # "atr_level": current live H4 ATR in pips, a volatility-regime signal
                gate_value = h4_atr_values[h4_index] * 10000.0
            if order == "rule_first":
                regime = "rule" if gate_value < threshold_atr else "stat"
            else:
                regime = "stat" if gate_value < threshold_atr else "rule"

            stop_hit = float(bid_bar.low) <= position.stop_loss if is_buy else float(ask_bar.high) >= position.stop_loss
            if stop_hit:
                price = min(float(bid_bar.open), position.stop_loss) - slip if is_buy else max(float(ask_bar.open), position.stop_loss) + slip
                close(position, timestamp, price, "protective_stop")
                continue
            target_hit = float(bid_bar.high) >= position.take_profit if is_buy else float(ask_bar.low) <= position.take_profit
            if target_hit:
                price = max(float(bid_bar.open), position.take_profit) - slip if is_buy else min(float(ask_bar.open), position.take_profit) + slip
                close(position, timestamp, price, "take_profit")
                continue

            if regime == "rule":
                if exit_context is None:
                    snapshots = {"M5": series["M5"].snapshot(base_index), "M15": series["M15"].snapshot(m15_index), "H4": series["H4"].snapshot(h4_index)}
                    if scope_name == "M30":
                        snapshots["M30"] = series["M30"].snapshot(m30_index)
                    exit_context = ExitFamilyContext(snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"])
                profit = direction * (executable - position.entry_price) * UNITS
                managed = ManagedPosition(str(position.cohort_id), "EUR_USD", position.side,
                                           73834 if position.profile == 1 else 63834,
                                           position.entry_price, float(bid_bar.close), profit,
                                           position.stop_loss, position.take_profit,
                                           max(0, current_h4 - position.entry_h4_index))
                if position.profile == 1:
                    decision = up_exit.evaluate(managed, exit_context)
                else:
                    decision, position.track = down_exit.evaluate(managed, exit_context, position.track)
                if decision is not None:
                    if decision.close_immediately:
                        price = executable - slip if is_buy else executable + slip
                        close(position, timestamp, price, decision.reason)
                        continue
                    position.stop_loss = decision.stop_loss
                    position.take_profit = decision.take_profit
            else:
                if m15_index != position.last_m15_index:
                    position.last_m15_index = m15_index
                    reached = math.floor((progress_atr + 1e-12) / CHECKPOINT_ATR)
                    if reached >= position.next_checkpoint:
                        position.next_checkpoint = reached + 1
                        window = rsi_values[m15_index - RSI_WINDOW + 1: m15_index + 1]
                        directional = window if is_buy else 100.0 - window
                        rejected, _, _ = reject_rsi_strength(directional, RSI_NULL, ALPHA, "student_t")
                        if rejected:
                            price = executable - slip if is_buy else executable + slip
                            close(position, timestamp, price, "rsi_mean_exit")
                            continue
            survivors.append(position)
        active = survivors

        if new_rows is not None:
            active.extend(activate(r, timestamp, current_h4, h4_atr_values[h4_index]) for r in new_rows.itertuples(index=False) if r.profile == 1)

    final_index = min(len(common) - 1, int(common.searchsorted(end, side="left") - 1))
    timestamp = common[final_index]
    for position in active:
        raw = float(bid.iloc[final_index].close if position.side is OrderSide.BUY else ask.iloc[final_index].close)
        price = raw - slip if position.side is OrderSide.BUY else raw + slip
        close(position, timestamp, price, "end_of_test")
    return pd.DataFrame(results)


def metrics(values: pd.Series) -> dict[str, float]:
    gains = float(values[values > 0].sum())
    losses = float(-values[values < 0].sum())
    sd = float(values.std(ddof=1)) if len(values) > 1 else 0.0
    t = float(values.mean() / sd * math.sqrt(len(values))) if sd else 0.0
    return {
        "trades": int(len(values)), "win_rate": float((values > 0).mean()),
        "profit_factor": gains / losses if losses else 99.9,
        "net_r": float(values.sum()), "mean_r": float(values.mean()), "median_r": float(values.median()),
        "t_stat": t,
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cohorts = {name: _load_cohort(cfg["cohort"]) for name, cfg in ERAS.items()}
    thresholds = [1.0, 2.0, 3.0, 4.0]
    orders = ["rule_first", "stat_first"]
    summary = []
    for order in orders:
        for threshold in thresholds:
            frames = []
            for era_name, cfg in ERAS.items():
                print(f"order={order} threshold={threshold} era={era_name}", flush=True)
                frames.append(simulate_era(cfg, cohorts[era_name], threshold, order))
            combined = pd.concat(frames, ignore_index=True)
            m = metrics(combined.switch_r)
            m.update(order=order, threshold_atr=threshold)
            summary.append(m)
            combined.to_csv(OUT / f"trades_{order}_{threshold}.csv.gz", index=False, compression="gzip")
            print(json.dumps(m), flush=True)
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "question": "Does an ATR-progress regime switch between the rule exit and the statistical exit beat either pure policy?",
        "reference": {
            "pure_rule_exit": "see backtest.py / p1p2-exit-overlay-study.md",
            "pure_statistical_exit": "see rsi_mean_exit_comparison.py",
        },
        "sweep": summary,
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
