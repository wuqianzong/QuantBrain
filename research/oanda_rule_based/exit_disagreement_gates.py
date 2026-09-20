"""Which market signal best captures genuine directional disagreement,
as opposed to just movement magnitude (ATR)? Tests five candidates as the
gate into statistical governance, all computed on H1, all calibrated to
gate roughly the same ~20% share of bars as the original H1-ATR gate
(matching methodology, not re-guessing thresholds):

- efficiency_ratio: net H1 progress / total path length over 14 bars.
  LOW = choppy, little net progress despite movement (disagreement).
  Gate: ER <= 0.097 (p20).
- adx: MetaTrader-standard ADX(14) on H1. LOW = weak directional
  conviction. Gate: ADX <= 19.85 (p20).
- body_range: |close-open|/(high-low) per H1 bar, averaged over 14 bars.
  LOW = indecision candles, two-sided fighting within bars.
  Gate: avg <= 0.393 (p20).
- ma_divergence: |SMA5 - SMA25| / H1 ATR(14). HIGH = short and long-term
  consensus have pulled apart. Gate: ratio >= 1.917 (p80).
- rsi_price_corr: rolling 14-bar correlation between H1 close and RSI(14).
  LOW = price and momentum have decoupled. Gate: corr <= 0.826 (p20).

Everything else matches the locked design: entry-fixed H4-ATR checkpoint
grid, 32-bar M15 RSI window, H0=50, one-way ratchet, close immediately on
rejection.

Run: python -m research.oanda_rule_based.exit_disagreement_gates --signal efficiency_ratio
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
from quantbrain.market.indicators import adx, atr, rsi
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
CHECKPOINT_ATR = 0.5
WINDOW = 32
RSI_NULL = 50.0
OUT = Path("artifacts/oanda_rule_based_exit_switch")

SIGNAL_CONFIGS = {
    "efficiency_ratio": dict(threshold=0.097, direction="below"),
    "adx": dict(threshold=19.851, direction="below"),
    "body_range": dict(threshold=0.393, direction="below"),
    "ma_divergence": dict(threshold=1.917, direction="above"),
    "rsi_price_corr": dict(threshold=0.826, direction="below"),
}


def compute_signal(h1: pd.DataFrame, signal: str) -> np.ndarray:
    h = h1.high.astype(float).to_numpy()
    l = h1.low.astype(float).to_numpy()
    c = h1.close.astype(float).to_numpy()
    o = h1.open.astype(float).to_numpy()
    close_s = pd.Series(c, index=h1.index)

    if signal == "efficiency_ratio":
        net = (close_s - close_s.shift(14)).abs()
        path = close_s.diff().abs().rolling(14).sum()
        return (net / path).replace([np.inf, -np.inf], np.nan).to_numpy()
    if signal == "adx":
        adx_vals, _, _ = adx(h.tolist(), l.tolist(), c.tolist(), 14)
        return pd.Series(adx_vals, index=h1.index).replace(0.0, np.nan).to_numpy()
    if signal == "body_range":
        body = np.abs(c - o)
        rng = h - l
        return pd.Series(np.where(rng > 0, body / rng, np.nan), index=h1.index).rolling(14).mean().to_numpy()
    if signal == "ma_divergence":
        fast = close_s.rolling(5).mean()
        slow = close_s.rolling(25).mean()
        atr_vals = atr(h.tolist(), l.tolist(), c.tolist(), 14)
        atr_s = pd.Series([np.nan if x is None else float(x) for x in atr_vals], index=h1.index)
        return ((fast - slow).abs() / atr_s).to_numpy()
    if signal == "rsi_price_corr":
        rsi_vals = rsi(c.tolist(), 14)
        rsi_s = pd.Series([np.nan if x is None else float(x) for x in rsi_vals], index=h1.index)
        return close_s.rolling(14).corr(rsi_s).to_numpy()
    raise ValueError(signal)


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


def simulate_era(era_cfg: dict, cohort: pd.DataFrame, signal: str, log_checkpoints: bool = False, freeze_only: bool = False) -> pd.DataFrame:
    cfg = SIGNAL_CONFIGS[signal]
    m5_dir = era_cfg["m5"]
    bid, ask = _frame(m5_dir / "m5_bid.csv.gz"), _frame(m5_dir / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(era_cfg["m15"])
    m30 = aggregate(m15, 30)
    h4 = _frame(era_cfg["h4"])
    h1 = aggregate(m15, 60)
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    start, end = pd.Timestamp(era_cfg["start"], tz="UTC"), pd.Timestamp(era_cfg["end"], tz="UTC")
    warmup = start - pd.Timedelta(days=400)
    bid, ask = bid[(bid.index >= warmup) & (bid.index < end)], ask[(ask.index >= warmup) & (ask.index < end)]
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    gate_values_full = compute_signal(h1, signal)
    m15, m30, h4, h1 = (f[(f.index >= warmup) & (f.index < end)] for f in (m15, m30, h4, h1))
    gate_series = pd.Series(gate_values_full, index=aggregate(_frame(era_cfg["m15"]), 60).index)
    gate_series = gate_series[(gate_series.index >= warmup) & (gate_series.index < end)]
    gate_values = gate_series.reindex(h1.index).to_numpy()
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
                      current_h4, entry_atr, stop, take_profit, float(row.initial_risk_usd))

    def close(position: Active, timestamp: pd.Timestamp, price: float, reason: str) -> None:
        direction = 1.0 if position.side is OrderSide.BUY else -1.0
        net_usd = direction * (price - position.entry_price) * UNITS
        r = net_usd / position.initial_risk_usd
        results.append({
            "cohort_id": position.cohort_id, "profile": position.profile, "side": position.side.value,
            "entry_time": position.entry_time, "exit_time": timestamp, "switch_r": r, "exit_reason": reason,
        })
        final_r[position.cohort_id] = r

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        if timestamp >= end:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        m30_index = _latest_closed(m30.index, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        h1_index, _ = _h4_indices(h1.index, end_of_bar)
        if min(m15_index, m30_index, h4_index, h1_index) < 259:
            continue
        gv = gate_values[h1_index]
        if not math.isfinite(gv) or m15_index < WINDOW - 1 or not math.isfinite(rsi_values[m15_index]):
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
            gated = (gv <= cfg["threshold"]) if cfg["direction"] == "below" else (gv >= cfg["threshold"])
            regime = "stat" if gated else "rule"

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
                        if log_checkpoints:
                            close_now_price = executable - slip if is_buy else executable + slip
                            close_now_r = direction * (close_now_price - position.entry_price) * UNITS / position.initial_risk_usd
                            checkpoints.append(dict(cohort_id=position.cohort_id, timestamp=timestamp, close_now_r=close_now_r))
                        window = rsi_values[m15_index - WINDOW + 1: m15_index + 1]
                        directional = window if is_buy else 100.0 - window
                        rejected, _, _ = reject_rsi_strength(directional, RSI_NULL, ALPHA, "student_t")
                        if rejected and not freeze_only:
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

    trades = pd.DataFrame(results)
    if log_checkpoints:
        cp = pd.DataFrame(checkpoints)
        if len(cp):
            cp["final_r"] = cp.cohort_id.map(final_r)
            cp["value_of_closing"] = cp.close_now_r - cp.final_r
        return trades, cp
    return trades


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--signal", required=True, choices=list(SIGNAL_CONFIGS))
    parser.add_argument("--freeze-only", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    cohorts = {name: _load_cohort(cfg["cohort"]) for name, cfg in ERAS.items()}
    trade_frames, cp_frames = [], []
    for era_name, cfg in ERAS.items():
        print(f"signal={args.signal} freeze_only={args.freeze_only} era={era_name}", flush=True)
        trades, cp = simulate_era(cfg, cohorts[era_name], args.signal, log_checkpoints=True, freeze_only=args.freeze_only)
        trade_frames.append(trades)
        cp_frames.append(cp)
    trades_all = pd.concat(trade_frames, ignore_index=True)
    cp_all = pd.concat(cp_frames, ignore_index=True)
    suffix = "_frozen" if args.freeze_only else ""
    trades_all.to_csv(OUT / f"trades_disagree_{args.signal}{suffix}.csv.gz", index=False, compression="gzip")
    cp_all.to_csv(OUT / f"checkpoints_disagree_{args.signal}{suffix}.csv", index=False)
    print(f"{args.signal}{suffix}: n={len(trades_all)}, rsi_mean_exit={(trades_all.exit_reason=='rsi_mean_exit').sum()}, checkpoints={len(cp_all)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
