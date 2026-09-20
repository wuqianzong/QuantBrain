"""Is the RSI-based selection of which checkpoint to bail at meaningfully
better than randomly bailing at ~9 similarly-eligible checkpoints, or is
the +6.0R indistinguishable from luck given how few events there are?

Reuses the "both_frozen" trajectory (gate + freeze, no RSI test) as the
"never intervene" counterfactual. For every checkpoint crossing that occurs
while a trade is gated into statistical regime, records the R the trade
would lock in by closing right there, versus the trade's actual final R
under both_frozen (never closing early). The difference is the value of
closing at that specific checkpoint. The real RSI mechanism selected 9
specific checkpoints to act on; this draws thousands of random 9-checkpoint
selections from the same pool and compares.

Run: python -m research.oanda_rule_based.exit_placebo_test
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.market.indicators import atr
from quantbrain.strategies.rule_based_trend_exits import SellProfitTrack
from research.oanda_profile5.timeframe_sweep import _frame, aggregate
from research.oanda_rule_based.backtest import _h4_indices, _latest_closed
from research.oanda_rule_based.exit_regime_switch import ERAS, _load_cohort

UNITS = 1_000.0
PIP_SIZE = 0.0001
SLIPPAGE_PIPS_PER_SIDE = 0.1
CHECKPOINT_ATR = 0.5
OUT = Path("artifacts/oanda_rule_based_exit_switch")

GATE_MINUTES = 60
GATE_THRESHOLD_PIPS = 19.1


@dataclass
class Active:
    cohort_id: int
    profile: int
    side: OrderSide
    entry_time: pd.Timestamp
    entry_price: float
    entry_h4_atr: float
    stop_loss: float
    take_profit: float
    initial_risk_usd: float
    next_checkpoint: int = 1
    last_m15_index: int = -1


def simulate_era(era_cfg: dict, cohort: pd.DataFrame) -> pd.DataFrame:
    """Replays both_frozen (never close early) and logs every gated
    checkpoint crossing along the way, plus each trade's final R."""
    m5_dir = era_cfg["m5"]
    bid, ask = _frame(m5_dir / "m5_bid.csv.gz"), _frame(m5_dir / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(era_cfg["m15"])
    h4 = _frame(era_cfg["h4"])
    gate_tf = aggregate(m15, GATE_MINUTES)
    start, end = pd.Timestamp(era_cfg["start"], tz="UTC"), pd.Timestamp(era_cfg["end"], tz="UTC")
    warmup = start - pd.Timedelta(days=400)
    bid, ask = bid[(bid.index >= warmup) & (bid.index < end)], ask[(ask.index >= warmup) & (ask.index < end)]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15, h4, gate_tf = (f[(f.index >= warmup) & (f.index < end)] for f in (m15, h4, gate_tf))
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
    final_r: dict[int, float] = {}
    checkpoints: list[dict[str, Any]] = []

    def activate(row: Any, timestamp: pd.Timestamp, entry_atr: float) -> Active:
        side = OrderSide.BUY if row.side == "BUY" else OrderSide.SELL
        risk_price = float(row.initial_risk_usd) / UNITS
        entry_price = float(row.entry_price)
        stop = entry_price - risk_price if side is OrderSide.BUY else entry_price + risk_price
        target_dist = 0.05 if row.profile == 1 else 0.02
        take_profit = entry_price + target_dist if side is OrderSide.BUY else entry_price - target_dist
        return Active(int(row.cohort_id), int(row.profile), side, timestamp, entry_price,
                      entry_atr, stop, take_profit, float(row.initial_risk_usd))

    def finalize(position: Active, price: float) -> None:
        direction = 1.0 if position.side is OrderSide.BUY else -1.0
        net_usd = direction * (price - position.entry_price) * UNITS
        final_r[position.cohort_id] = net_usd / position.initial_risk_usd

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        if timestamp >= end:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        h4_current, h4_index = _h4_indices(h4.index, end_of_bar)
        gate_index, _ = _h4_indices(gate_tf.index, end_of_bar)
        if min(m15_index, h4_index, gate_index) < 259 or not math.isfinite(gate_atr_values[gate_index]):
            continue
        bid_bar, ask_bar = bid.iloc[base_index], ask.iloc[base_index]
        new_rows = by_time.get(timestamp)
        if new_rows is not None:
            active.extend(activate(r, timestamp, h4_atr_values[h4_index]) for r in new_rows.itertuples(index=False) if r.profile == 2)

        survivors: list[Active] = []
        for position in active:
            is_buy = position.side is OrderSide.BUY
            direction = 1.0 if is_buy else -1.0
            executable = float(bid_bar.close if is_buy else ask_bar.close)
            progress_atr = direction * (executable - position.entry_price) / position.entry_h4_atr
            gated = (gate_atr_values[gate_index] * 10000.0) >= GATE_THRESHOLD_PIPS

            stop_hit = float(bid_bar.low) <= position.stop_loss if is_buy else float(ask_bar.high) >= position.stop_loss
            if stop_hit:
                price = min(float(bid_bar.open), position.stop_loss) - slip if is_buy else max(float(ask_bar.open), position.stop_loss) + slip
                finalize(position, price)
                continue
            target_hit = float(bid_bar.high) >= position.take_profit if is_buy else float(ask_bar.low) <= position.take_profit
            if target_hit:
                price = max(float(bid_bar.open), position.take_profit) - slip if is_buy else min(float(ask_bar.open), position.take_profit) + slip
                finalize(position, price)
                continue

            if gated and m15_index != position.last_m15_index:
                position.last_m15_index = m15_index
                reached = math.floor((progress_atr + 1e-12) / CHECKPOINT_ATR)
                if reached >= position.next_checkpoint:
                    position.next_checkpoint = reached + 1
                    close_now_price = executable - slip if is_buy else executable + slip
                    close_now_r = direction * (close_now_price - position.entry_price) * UNITS / position.initial_risk_usd
                    checkpoints.append(dict(cohort_id=position.cohort_id, timestamp=timestamp,
                                             checkpoint_atr=reached * CHECKPOINT_ATR, close_now_r=close_now_r))
            survivors.append(position)
        active = survivors
        if new_rows is not None:
            active.extend(activate(r, timestamp, h4_atr_values[h4_index]) for r in new_rows.itertuples(index=False) if r.profile == 1)

    final_index = min(len(common) - 1, int(common.searchsorted(end, side="left") - 1))
    for position in active:
        raw = float(bid.iloc[final_index].close if position.side is OrderSide.BUY else ask.iloc[final_index].close)
        price = raw - slip if position.side is OrderSide.BUY else raw + slip
        finalize(position, price)

    cp = pd.DataFrame(checkpoints)
    cp["final_r"] = cp.cohort_id.map(final_r)
    cp["value_of_closing"] = cp.close_now_r - cp.final_r
    return cp


def main() -> None:
    cohorts = {name: _load_cohort(cfg["cohort"]) for name, cfg in ERAS.items()}
    frames = []
    for era_name, cfg in ERAS.items():
        print(f"replaying placebo-pool build: {era_name}", flush=True)
        frames.append(simulate_era(cfg, cohorts[era_name]))
    pool = pd.concat(frames, ignore_index=True)
    pool.to_csv(OUT / "checkpoint_pool.csv", index=False)
    print("done, checkpoint opportunities logged:", len(pool))


if __name__ == "__main__":
    main()
