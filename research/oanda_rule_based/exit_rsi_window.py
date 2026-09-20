"""RSI test window-size and dual-window-consensus experiments.

Holds the validated best design fixed (H1 volatility gate at 19.1 pips,
M15 RSI, entry-fixed H4-ATR checkpoint grid, close immediately on rejection)
and varies only the statistical test's window length. Two experiment types:

- Single window: reject using only the latest `window` M15 RSI observations
  (16 = 1 H4, 30 = original/~1.9 H4, 32 = exactly 2 H4, 48 = 3 H4).
- Consensus: reject only if BOTH the `window` and `consensus_window` tests
  reject, requiring two independent time-window scales to agree before
  cutting a trade -- aimed directly at the false-positive cost identified
  in the 2021 drawdown analysis (single-window rejections that cut short
  what turned out to be large winners).

Run: python -m research.oanda_rule_based.exit_rsi_window
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr, rsi
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily, ExitFamilyContext, ManagedPosition, SellProfitTrack, UptrendExitFamily,
)
from research.oanda_profile5.h3_rsi_exit import reject_rsi_strength
from research.oanda_profile5.timeframe_sweep import _frame, aggregate
from research.oanda_rule_based.backtest import HistoricalSnapshots, _h4_indices, _latest_closed, _prepare_scope, _scope_name
from research.oanda_rule_based.exit_regime_switch import ERAS, _load_cohort

UNITS = 1_000.0
PIP_SIZE = 0.0001
SLIPPAGE_PIPS_PER_SIDE = 0.1
RSI_NULL = 60.0
ALPHA = 0.05
CHECKPOINT_ATR = 0.5
OUT = Path("artifacts/oanda_rule_based_exit_switch")

GATE_MINUTES = 60
GATE_THRESHOLD_PIPS = 19.1

CONFIGS = {
    "w16": dict(window=16, consensus=None),
    "w30": dict(window=30, consensus=None),   # original
    "w32": dict(window=32, consensus=None),   # exactly 2 H4
    "w48": dict(window=48, consensus=None),   # 3 H4
    "consensus_30_60": dict(window=30, consensus=60),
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


def simulate_era(era_cfg: dict, cohort: pd.DataFrame, window: int, consensus: int | None) -> pd.DataFrame:
    m5_dir = era_cfg["m5"]
    bid, ask = _frame(m5_dir / "m5_bid.csv.gz"), _frame(m5_dir / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(era_cfg["m15"])
    m30 = aggregate(m15, 30)
    h4 = _frame(era_cfg["h4"])
    gate_tf = aggregate(m15, GATE_MINUTES)
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    start, end = pd.Timestamp(era_cfg["start"], tz="UTC"), pd.Timestamp(era_cfg["end"], tz="UTC")
    warmup = start - pd.Timedelta(days=400)
    bid, ask = bid[(bid.index >= warmup) & (bid.index < end)], ask[(ask.index >= warmup) & (ask.index < end)]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15, m30, h4, gate_tf = (f[(f.index >= warmup) & (f.index < end)] for f in (m15, m30, h4, gate_tf))
    series = {
        "M5": HistoricalSnapshots(bid, "M5"), "M15": HistoricalSnapshots(m15, "M15"),
        "M30": HistoricalSnapshots(m30, "M30"), "H4": HistoricalSnapshots(h4, "H4"),
    }
    _prepare_scope(series["M30"])
    rsi_values = np.array([np.nan if x is None else float(x) for x in rsi(m15.close.astype(float).tolist(), 14)])
    h4_atr_values = np.array([
        np.nan if x is None else float(x)
        for x in atr(h4.high.astype(float).tolist(), h4.low.astype(float).tolist(), h4.close.astype(float).tolist(), 14)
    ])
    gate_atr_values = np.array([
        np.nan if x is None else float(x)
        for x in atr(gate_tf.high.astype(float).tolist(), gate_tf.low.astype(float).tolist(), gate_tf.close.astype(float).tolist(), 14)
    ])
    slip = SLIPPAGE_PIPS_PER_SIDE * PIP_SIZE
    first = max(260, int(common.searchsorted(start, side="left")))
    by_time = {t: g for t, g in cohort.groupby("entry_time", sort=False)}
    active: list[Active] = []
    results: list[dict[str, Any]] = []
    max_window = max(window, consensus or 0)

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
        gate_index, _ = _h4_indices(gate_tf.index, end_of_bar)
        if min(m15_index, m30_index, h4_index, gate_index) < 259:
            continue
        if not math.isfinite(gate_atr_values[gate_index]) or m15_index < max_window - 1 or not math.isfinite(rsi_values[m15_index]):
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
            gate_pips = gate_atr_values[gate_index] * 10000.0
            regime = "rule" if gate_pips < GATE_THRESHOLD_PIPS else "stat"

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
                        w1 = rsi_values[m15_index - window + 1: m15_index + 1]
                        d1 = w1 if is_buy else 100.0 - w1
                        rejected, _, _ = reject_rsi_strength(d1, RSI_NULL, ALPHA, "student_t")
                        if rejected and consensus is not None:
                            w2 = rsi_values[m15_index - consensus + 1: m15_index + 1]
                            d2 = w2 if is_buy else 100.0 - w2
                            rejected2, _, _ = reject_rsi_strength(d2, RSI_NULL, ALPHA, "student_t")
                            rejected = rejected and rejected2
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


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cohorts = {name: _load_cohort(cfg["cohort"]) for name, cfg in ERAS.items()}
    for name, cfg_params in CONFIGS.items():
        frames = []
        for era_name, cfg in ERAS.items():
            print(f"config={name} era={era_name}", flush=True)
            frames.append(simulate_era(cfg, cohorts[era_name], cfg_params["window"], cfg_params["consensus"]))
        combined = pd.concat(frames, ignore_index=True)
        combined.to_csv(OUT / f"trades_rsiwindow_{name}.csv.gz", index=False, compression="gzip")
        print(f"{name}: n={len(combined)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
