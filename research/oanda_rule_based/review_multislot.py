"""[Fable review 2026-09-16, research-only] Research-only P1/P2 replay with up to K concurrent positions.

Same entry rules, same exit families, same execution model as
research/oanda_rule_based/exit_overlay_harness.py. The only change is the
portfolio constraint: instead of one position OR one pending order at a time,
up to K slots may be occupied (positions + pending orders), still at most one
new entry per profile per H4 bar. Each position is managed independently by
its family; Profile 2 positions carry their own SellProfitTrack.

Each trade records how many positions were open at its entry (slot_index),
and whether a same-profile position was open, so the value of the entries
that the production constraint currently discards can be read directly.

Usage: python -m research.oanda_rule_based.review_multislot DATASET K OUTDIR
"""
from __future__ import annotations
import sys, json, time
from pathlib import Path
from typing import Any
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from quantbrain.domain import OrderSide, Quote
from quantbrain.strategies.rule_based_trend import (
    MacdCross, RuleBasedTrendContext, RuleBasedTrendEntries, current_macd_cross, infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily, ExitFamilyContext, ManagedPosition, UptrendExitFamily,
)
from research.oanda_rule_based.backtest import (
    HistoricalSnapshots, Pending, Position, _h4_indices, _latest_closed, _pnl, _prepare_scope, _scope_name,
)
from research.oanda_profile5.timeframe_sweep import _frame, aggregate
from research.oanda_rule_based.review_threshold_variant import DATASETS, metrics


def simulate(dataset: str, max_slots: int, units: float = 1000.0, slippage_pips_per_side: float = 0.1) -> pd.DataFrame:
    cfg = DATASETS[dataset]
    instrument = cfg["instrument"]
    bid, ask = _frame(cfg["m5"] / "m5_bid.csv.gz"), _frame(cfg["m5"] / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(cfg["m15"]); m30 = aggregate(m15, 30); h4 = _frame(cfg["h4"])
    entries = RuleBasedTrendEntries()
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    trade_cross = compared_cross = MacdCross.UNCERTAIN
    positions: list[Position] = []
    pendings: list[Pending] = []
    last_activity_h4: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    slip = slippage_pips_per_side * 0.0001
    start_ts, end_ts = pd.Timestamp(cfg["start"], tz="UTC"), pd.Timestamp(cfg["end"], tz="UTC")
    warmup_start = start_ts - pd.Timedelta(days=400)
    bid = bid[(bid.index >= warmup_start) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warmup_start) & (ask.index < end_ts)]
    m15, m30, h4 = (f[(f.index >= warmup_start) & (f.index < end_ts)] for f in (m15, m30, h4))
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    series = {"M5": HistoricalSnapshots(bid, "M5"), "M15": HistoricalSnapshots(m15, "M15"),
              "M30": HistoricalSnapshots(m30, "M30"), "H4": HistoricalSnapshots(h4, "H4")}
    _prepare_scope(series["M30"])
    first = max(260, int(common.searchsorted(start_ts, side="left")))
    meta: dict[int, dict[str, Any]] = {}   # id(position) -> slot info
    seq = 0

    def close_position(pos: Position, timestamp, price, reason, current_h4):
        net = _pnl(pos, price, units)
        info = meta.pop(id(pos))
        results.append({**info, "profile": pos.profile, "side": pos.side.value, "entry_time": pos.entry_time, "exit_time": timestamp,
                        "entry_price": pos.entry_price, "exit_price": price, "net_usd": net, "net_r": net / pos.initial_risk_usd,
                        "initial_risk_usd": pos.initial_risk_usd,
                        "holding_hours": (timestamp - pos.entry_time).total_seconds() / 3600.0, "exit_reason": reason})
        last_activity_h4[pos.profile] = current_h4

    def open_position(pos: Position, order_type: str):
        nonlocal seq
        seq += 1
        meta[id(pos)] = {"trade_seq": seq, "order_type": order_type, "slot_index": len(positions),
                         "same_profile_open": int(any(p.profile == pos.profile for p in positions)),
                         "open_profit_r_same_profile": max([_pnl(p, pos.entry_price, units) / p.initial_risk_usd for p in positions if p.profile == pos.profile], default=float("nan"))}
        positions.append(pos)

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        if timestamp >= end_ts:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        m30_index = _latest_closed(m30.index, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        if min(m15_index, m30_index, h4_index) < 259:
            continue
        scope_name = _scope_name(series["M30"], m30_index)
        snapshots = {"M5": series["M5"].snapshot(base_index), "M15": series["M15"].snapshot(m15_index), "H4": series["H4"].snapshot(h4_index)}
        if scope_name == "M30":
            snapshots["M30"] = series["M30"].snapshot(m30_index)
        trade_cross = current_macd_cross(snapshots["M5"], trade_cross)
        compared_cross = current_macd_cross(snapshots["M15"], compared_cross)
        context = RuleBasedTrendContext(snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"],
                                        infer_recent_trend(snapshots["M5"]), trade_cross, compared_cross)
        bid_bar, ask_bar = bid.iloc[base_index], ask.iloc[base_index]

        # pending limit orders (Profile 2 sell limits)
        keep: list[Pending] = []
        for pend in pendings:
            if timestamp >= pend.expiry_time:
                continue
            if float(ask_bar.high) >= pend.decision.entry_price:
                fill = max(float(ask_bar.open), pend.decision.entry_price) - slip
                risk = abs(pend.decision.stop_loss - fill) * units
                open_position(Position(2, OrderSide.SELL, timestamp, current_h4, fill, pend.decision.stop_loss, pend.decision.take_profit, risk), "LIMIT")
            else:
                keep.append(pend)
        pendings = keep

        # barriers
        survivors: list[Position] = []
        for pos in positions:
            if pos.side is OrderSide.BUY:
                if float(bid_bar.low) <= pos.stop_loss:
                    close_position(pos, timestamp, min(float(bid_bar.open), pos.stop_loss) - slip, f"protective_stop:{pos.last_protection_reason}", current_h4); continue
                if float(bid_bar.high) >= pos.take_profit:
                    close_position(pos, timestamp, max(float(bid_bar.open), pos.take_profit) - slip, "take_profit", current_h4); continue
            else:
                if float(ask_bar.high) >= pos.stop_loss:
                    close_position(pos, timestamp, max(float(ask_bar.open), pos.stop_loss) + slip, f"protective_stop:{pos.last_protection_reason}", current_h4); continue
                if float(ask_bar.low) <= pos.take_profit:
                    close_position(pos, timestamp, min(float(ask_bar.open), pos.take_profit) + slip, "take_profit", current_h4); continue
            survivors.append(pos)
        positions = survivors

        # family management
        exit_context = ExitFamilyContext(snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"])
        survivors = []
        for pos in positions:
            is_buy = pos.side is OrderSide.BUY
            executable_close = float(bid_bar.close if is_buy else ask_bar.close)
            profit = _pnl(pos, executable_close, units)
            bars_open = max(0, current_h4 - pos.entry_h4_index)
            managed = ManagedPosition(str(meta[id(pos)]["trade_seq"]), instrument, pos.side, 73834 if pos.profile == 1 else 63834,
                                      pos.entry_price, float(bid_bar.close), profit, pos.stop_loss, pos.take_profit, bars_open)
            if pos.profile == 1:
                decision = up_exit.evaluate(managed, exit_context)
            else:
                decision, pos.track = down_exit.evaluate(managed, exit_context, pos.track)
            if decision is not None:
                if decision.close_immediately:
                    close_position(pos, timestamp, executable_close - slip if is_buy else executable_close + slip, decision.reason, current_h4); continue
                pos.stop_loss = decision.stop_loss
                pos.take_profit = decision.take_profit
                pos.last_protection_reason = decision.reason
            survivors.append(pos)
        positions = survivors

        # entries
        if len(positions) + len(pendings) >= max_slots:
            continue
        quote = Quote(instrument, end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
        for evaluator in (entries.profile1, entries.profile2):
            decision = evaluator(context, quote)
            if decision is None or last_activity_h4.get(decision.profile) == current_h4:
                continue
            last_activity_h4[decision.profile] = current_h4
            if decision.order_type.value == "LIMIT":
                pendings.append(Pending(decision, timestamp, timestamp + pd.Timedelta(minutes=decision.expiration_minutes), current_h4))
            else:
                fill = (float(ask_bar.close) + slip) if decision.side is OrderSide.BUY else (float(bid_bar.close) - slip)
                risk = abs(decision.stop_loss - fill) * units
                open_position(Position(decision.profile, decision.side, timestamp, current_h4, fill, decision.stop_loss, decision.take_profit, risk), "MARKET")
            break

    final_index = min(len(common) - 1, int(common.searchsorted(end_ts, side="left") - 1))
    current_h4, _ = _h4_indices(h4.index, common[final_index] + pd.Timedelta(minutes=5))
    for pos in list(positions):
        raw = float((bid if pos.side is OrderSide.BUY else ask).iloc[final_index].close)
        close_position(pos, common[final_index], raw - slip if pos.side is OrderSide.BUY else raw + slip, "end_of_test", current_h4)
    return pd.DataFrame(results)


if __name__ == "__main__":
    ds, k, out = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    trades = simulate(ds, k)
    trades.to_csv(out / f"multislot{k}_{ds}.csv.gz", index=False, compression="gzip")
    print(ds, f"K={k}", json.dumps(metrics(trades)), f"{time.time()-t0:.0f}s", flush=True)
