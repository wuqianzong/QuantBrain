"""Statistical exit as an alarm, rule exit as the second judge.

The position starts under statistical-exit management (initial stop, latest
30 M15 directional RSI test at each newly crossed +0.5 H4-ATR checkpoint).
The first time that test rejects "take profit now," the trade is NOT closed.
Instead control permanently hands off to the original rule-managed exit
family, which then decides -- via its own protective-stop tightening and
target management -- whether and when to actually close. No threshold is
swept: the handoff point is the statistical test's own trigger, wherever
that falls for each individual trade.

Run: python -m research.oanda_rule_based.exit_alarm_handoff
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
RSI_WINDOW = 30
RSI_NULL = 60.0
ALPHA = 0.05
CHECKPOINT_ATR = 0.5
OUT = Path("artifacts/oanda_rule_based_exit_switch")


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
    handed_off: bool = False  # permanent: True once a statistical rejection has fired
    ever_reached_checkpoint: bool = False  # diagnostic: did progress ever reach the threshold
    track: SellProfitTrack = field(default_factory=SellProfitTrack)
    last_tested_band: int | None = None  # bidirectional: retest whenever the current band differs, up or down
    last_m15_index: int = -1


MIN_PROGRESS_ATR = 2.0  # below this, rule exit always governs; validated as the best single non-swept threshold
ATR_LEVEL_PIPS = 40.0  # live H4 ATR threshold in pips for the "atr_level" signal


def simulate_era(era_cfg: dict, cohort: pd.DataFrame, on_reject: str = "handoff", signal: str = "progress") -> pd.DataFrame:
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
            "handed_off": position.handed_off, "ever_reached_checkpoint": position.ever_reached_checkpoint,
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

            progress_atr = direction * (executable - position.entry_price) / position.entry_h4_atr
            if signal == "progress":
                gate_value, threshold = progress_atr, MIN_PROGRESS_ATR
            else:  # "atr_level": live H4 ATR in pips gates regime; checkpoint banding still uses progress_atr
                gate_value, threshold = h4_atr_values[h4_index] * 10000.0, ATR_LEVEL_PIPS
            governing = "rule" if position.handed_off or gate_value < threshold else "stat"

            if governing == "rule":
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
            else:  # governing == "stat": statistical checkpoints active, not yet rejected
                position.ever_reached_checkpoint = True
                if m15_index != position.last_m15_index:
                    position.last_m15_index = m15_index
                    current_band = math.floor((progress_atr + 1e-12) / CHECKPOINT_ATR)
                    if current_band != position.last_tested_band:
                        position.last_tested_band = current_band
                        window = rsi_values[m15_index - RSI_WINDOW + 1: m15_index + 1]
                        directional = window if is_buy else 100.0 - window
                        rejected, _, _ = reject_rsi_strength(directional, RSI_NULL, ALPHA, "student_t")
                        if rejected:
                            if on_reject == "close":
                                price = executable - slip if is_buy else executable + slip
                                close(position, timestamp, price, "rsi_mean_exit")
                                continue
                            position.handed_off = True  # hand off; do not close this bar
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
    frames = []
    for era_name, cfg in ERAS.items():
        print(f"replaying alarm-handoff design: {era_name}", flush=True)
        frames.append(simulate_era(cfg, cohorts[era_name]))
    combined = pd.concat(frames, ignore_index=True)
    combined.to_csv(OUT / "trades_alarm_handoff.csv.gz", index=False, compression="gzip")
    print(f"handed off: {combined.handed_off.sum()} of {len(combined)} trades", flush=True)
    print(json.dumps({
        "trades": int(len(combined)), "handed_off": int(combined.handed_off.sum()),
        "net_r": float(combined.switch_r.sum()), "win_rate": float((combined.switch_r > 0).mean()),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
