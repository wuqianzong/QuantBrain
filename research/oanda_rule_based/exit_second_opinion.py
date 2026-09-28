"""Second opinion, corrected design: the family's own state machine still
runs exactly as it does today, but whenever it classifies a position as
something other than its own Trending/Momentum branches, ask whether the
trend still exists statistically:

- Reject (H0: trend exists, rejected) -> trend does not exist statistically.
  Apply the family's own Non-trending decision unchanged (Init/Else/Exit/
  Unct/trigger reason) -- current framework, no override.
- Do not reject -> trend exists. Reclassify the position to Trending and
  apply the family's OWN Trending-branch stop/target formula (the same
  "Momentum ATR S1/S2" / "Mmt1/Mmt2" calculation, reproduced verbatim from
  quantbrain/strategies/rule_based_trend_exits.py), instead of the
  Non-trending branch's decision. This does not invent a new state or
  freeze a stale level -- it reuses the framework's existing Trending SL/TP
  logic, just triggered by the statistical test instead of the momentum
  boolean gate.

This replaces an earlier "freeze the prior stop/target" design that was
tested and rejected: freezing could leave a position on an arbitrarily
stale, far-away stop with no relationship to current price/ATR, and one
2021 trade that would have been a +1.68R winner under pure rule exit
reversed hard and became a -1.02R loser after 387 bars frozen on a stale
stop. Reclassifying to the framework's own live Trending formula instead
of a frozen snapshot is the fix.

Also supports mode="always_reclassify": a mechanical ablation with no RSI
test at all -- every non-trending bar is unconditionally reclassified to
Trending. Compared against mode="rsi_reclassify" (the real design) to
check whether the statistical test is adding real selection value beyond
simply always trusting the Trending formula when the family itself is
unsure.

Run: python -m research.oanda_rule_based.exit_second_opinion
"""
from __future__ import annotations

import argparse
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
    _decision, _value,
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


def _uptrend_trending_decision(position: ManagedPosition, context: ExitFamilyContext) -> Any:
    """Reproduces UptrendExitFamily's Momentum ATR S1/S2 stop/target formula verbatim."""
    trend = context.trend
    risk = context.threshold_scale
    profit = position.profit_account_currency
    atr_now = _value(trend, "atr", -1)
    atr_previous = _value(trend, "atr", -2)
    if (profit < 4 * risk and _value(trend, "adx_minus_di", -2) > 5) or position.h4_bars_open <= 3:
        stop = position.entry_price - atr_now * 1.5
        label = "Momentum ATR S1"
    else:
        stop = _value(trend, "sma_25", -2)
        label = "Momentum ATR S2"
    target = _value(trend, "ibb_middle", -2 if label.endswith("S1") else -1) + atr_previous * 6.0
    return _decision(position, UptrendExitFamily.magic_prefix, stop, target, f"{label} (RSI reclass)")


def _downtrend_trending_decision(position: ManagedPosition, context: ExitFamilyContext) -> Any:
    """Reproduces DowntrendExitFamily's Mmt1/Mmt2 stop/target formula verbatim."""
    trend = context.trend
    risk = context.threshold_scale
    profit = position.profit_account_currency
    bars = position.h4_bars_open
    atr_now = _value(trend, "atr", -1)
    atr_previous = _value(trend, "atr", -2)
    if (profit < 4 * risk and _value(trend, "adx_plus_di", -2) > 5) or bars <= 8:
        stop = position.entry_price + atr_now * 1.5
        target = _value(trend, "sma_25", -2) - atr_previous * 6.0
        label = "Mmt1"
    else:
        stop = max(_value(trend, "sma_25", -2), _value(trend, "ema_50", -2)) + atr_now
        target = _value(trend, "ibb_middle", -1) - atr_previous * 6.0
        label = "Mmt2"
    return _decision(position, DowntrendExitFamily.magic_prefix, stop, target, f"{label} (RSI reclass)")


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
    last_m15_index: int = -1
    last_verdict: bool | None = None  # True = trend still exists per last test
    reclassifications: int = 0
    non_trending_bars: int = 0


def simulate_era(era_cfg: dict, cohort: pd.DataFrame, mode: str = "rsi_reclassify") -> tuple[pd.DataFrame, pd.DataFrame]:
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
    results: list[dict[str, Any]] = []
    reclass_log: list[dict[str, Any]] = []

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
            "reclassifications": position.reclassifications, "non_trending_bars": position.non_trending_bars,
        })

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
                close(position, timestamp, price, "protective_stop")
                continue
            target_hit = float(bid_bar.high) >= position.take_profit if is_buy else float(ask_bar.low) <= position.take_profit
            if target_hit:
                price = max(float(bid_bar.open), position.take_profit) - slip if is_buy else min(float(ask_bar.open), position.take_profit) + slip
                close(position, timestamp, price, "take_profit")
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
                    close(position, timestamp, price, decision.reason)
                    continue

                trending = decision.reason in TRENDING_LABELS
                if trending:
                    position.stop_loss = decision.stop_loss
                    position.take_profit = decision.take_profit
                else:
                    position.non_trending_bars += 1
                    if mode == "always_reclassify":
                        position.last_verdict = True
                    elif m15_index != position.last_m15_index:
                        position.last_m15_index = m15_index
                        window = rsi_values[m15_index - WINDOW + 1: m15_index + 1]
                        directional = window if is_buy else 100.0 - window
                        rejected, _, _ = reject_rsi_strength(directional, RSI_NULL, ALPHA, "student_t")
                        position.last_verdict = not rejected  # True: trend still exists

                    if position.last_verdict is True:
                        reclass = (
                            _uptrend_trending_decision(managed, exit_context) if is_buy
                            else _downtrend_trending_decision(managed, exit_context)
                        )
                        position.stop_loss = reclass.stop_loss
                        position.take_profit = reclass.take_profit
                        position.reclassifications += 1
                        reclass_log.append(dict(cohort_id=position.cohort_id, timestamp=timestamp, from_reason=decision.reason, to_reason=reclass.reason))
                    else:
                        position.stop_loss = decision.stop_loss
                        position.take_profit = decision.take_profit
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

    return pd.DataFrame(results), pd.DataFrame(reclass_log)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["rsi_reclassify", "always_reclassify"], default="rsi_reclassify")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    cohorts = {name: _load_cohort(cfg["cohort"]) for name, cfg in ERAS.items()}
    trade_frames, reclass_frames = [], []
    for era_name, cfg in ERAS.items():
        print(f"replaying second-opinion design ({args.mode}): {era_name}", flush=True)
        trades, reclass = simulate_era(cfg, cohorts[era_name], args.mode)
        trade_frames.append(trades)
        reclass_frames.append(reclass)
    trades_all = pd.concat(trade_frames, ignore_index=True)
    reclass_all = pd.concat(reclass_frames, ignore_index=True)
    suffix = "" if args.mode == "rsi_reclassify" else f"_{args.mode}"
    trades_all.to_csv(OUT / f"trades_second_opinion{suffix}.csv.gz", index=False, compression="gzip")
    reclass_all.to_csv(OUT / f"reclass_second_opinion{suffix}.csv", index=False)
    print(f"done, n={len(trades_all)}, total reclassifications={len(reclass_all)}, "
          f"trades with >=1 reclassification={(trades_all.reclassifications > 0).sum()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
