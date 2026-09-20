"""Diagnostic: is the RSI test actually good at detecting trend END
(the family's own "Exit-like" branches), or is that predictive power an
illusion that doesn't extend to "Uncertain-like" branches?

Replays the PURE rule-managed exit with no statistical override at all (so
every trade's final_r is the real, uncontaminated production outcome).  At
every M15 bar where the family's decision is non-trending, logs:
  - decision.reason (raw label)
  - category: "exit_like" (downtrend "Exit"; uptrend "Else ATR S1", which
    fires on the ADX/RSI-weakening condition) vs "uncertain_like" (Init,
    Unct, Else ATR S2, or any of the ~20 named overbuy/oversell/divergence
    triggers)
  - rsi_rejected: whether the H0=50/32-bar-M15/HAC-Student-t test rejects
    "trend still exists" at this checkpoint (computed but NOT acted on)
  - close_now_r: R if the position were closed at this instant
  - final_r: the trade's actual, uninfluenced final R (joined after)
  - value_of_closing = close_now_r - final_r

If the RSI test is genuinely detecting trend end, within exit_like bars
rsi_rejected=True should correlate with value_of_closing > 0 (closing now
would have been better than the family's own eventual path) more strongly
than within uncertain_like bars.

Run: python -m research.oanda_rule_based.exit_state_category_diagnostic
"""
from __future__ import annotations

import math
from dataclasses import dataclass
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
ALPHA = 0.05
WINDOW = 32
RSI_NULL = 50.0
OUT = Path("artifacts/oanda_rule_based_exit_switch")

TRENDING_LABELS = {"Momentum ATR S1", "Momentum ATR S2", "Mmt1", "Mmt2"}
EXIT_LIKE_LABELS = {"Exit", "Else ATR S1"}


def _categorize(reason: str) -> str:
    return "exit_like" if reason in EXIT_LIKE_LABELS else "uncertain_like"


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
    track: SellProfitTrack
    last_m15_index: int = -1


def simulate_era(era_cfg: dict, cohort: pd.DataFrame) -> pd.DataFrame:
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
        "M5": HistoricalSnapshots(bid, "M5"), "M15": HistoricalSnapshots(m15, "M15"),
        "M30": HistoricalSnapshots(m30, "M30"), "H4": HistoricalSnapshots(h4, "H4"),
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
    final_r: dict[int, float] = {}
    checkpoints: list[dict[str, Any]] = []

    def activate(row: Any, timestamp: pd.Timestamp, current_h4: int, entry_atr: float) -> Active:
        side = OrderSide.BUY if row.side == "BUY" else OrderSide.SELL
        risk_price = float(row.initial_risk_usd) / UNITS
        entry_price = float(row.entry_price)
        stop = entry_price - risk_price if side is OrderSide.BUY else entry_price + risk_price
        target_dist = 0.05 if row.profile == 1 else 0.02
        take_profit = entry_price + target_dist if side is OrderSide.BUY else entry_price - target_dist
        return Active(int(row.cohort_id), int(row.profile), side, timestamp, entry_price,
                      current_h4, entry_atr, stop, take_profit, float(row.initial_risk_usd), SellProfitTrack())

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
        m30_index = _latest_closed(m30.index, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        if min(m15_index, m30_index, h4_index) < 259 or m15_index < WINDOW - 1 or not math.isfinite(rsi_values[m15_index]):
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
                    finalize(position, price)
                    continue

                trending = decision.reason in TRENDING_LABELS
                if not trending and m15_index != position.last_m15_index:
                    position.last_m15_index = m15_index
                    window = rsi_values[m15_index - WINDOW + 1: m15_index + 1]
                    directional = window if is_buy else 100.0 - window
                    rejected, t_stat, _ = reject_rsi_strength(directional, RSI_NULL, ALPHA, "student_t")
                    close_now_price = executable - slip if is_buy else executable + slip
                    close_now_r = direction * (close_now_price - position.entry_price) * UNITS / position.initial_risk_usd
                    checkpoints.append(dict(
                        cohort_id=position.cohort_id, timestamp=timestamp, reason=decision.reason,
                        category=_categorize(decision.reason), rsi_rejected=bool(rejected), rsi_t_stat=t_stat,
                        close_now_r=close_now_r,
                    ))

                position.stop_loss = decision.stop_loss
                position.take_profit = decision.take_profit
            survivors.append(position)
        active = survivors

        if new_rows is not None:
            active.extend(activate(r, timestamp, current_h4, h4_atr_values[h4_index]) for r in new_rows.itertuples(index=False) if r.profile == 1)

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
        print(f"replaying pure-rule diagnostic pool: {era_name}", flush=True)
        frames.append(simulate_era(cfg, cohorts[era_name]))
    pool = pd.concat(frames, ignore_index=True)
    pool.to_csv(OUT / "state_category_checkpoint_pool.csv", index=False)
    print("done, checkpoint opportunities logged:", len(pool))

    print("\nreason label counts:\n", pool.reason.value_counts().to_string())
    print("\ncategory counts:\n", pool.category.value_counts().to_string())

    for category, group in pool.groupby("category"):
        print(f"\n=== {category} (n={len(group)}) ===")
        for verdict, sub in group.groupby("rsi_rejected"):
            label = "rejected (trend ended)" if verdict else "not rejected (trend exists)"
            print(f"  {label}: n={len(sub)}, mean value_of_closing={sub.value_of_closing.mean():.4f}, "
                  f"median={sub.value_of_closing.median():.4f}, "
                  f"share positive={float((sub.value_of_closing > 0).mean()):.3f}")


if __name__ == "__main__":
    main()
