"""Test allowing a 2nd same-direction P1/P2 trade after the 1st trade has been open >= X hours.

Motivation (operator question 2026-12-01):
    Trade 5155 on the demo console started to profit, pulled back toward entry,
    and then profited again. Under the single-position rule, a fresh signal in
    the same direction while the 1st trade is open is blocked. Does allowing a
    2nd same-direction trade once the 1st trade has been open >= X hours
    (X in {0, 12, 24, 48, 72, 96, 120, 168}) produce materially more profit
    and/or better risk-adjusted return?

Notes:
    - Uses the exact causal M5/M15/M30/H4 replay, entry rules, and exit families
      from research/oanda_rule_based/review_multislot.py.
    - Precomputes indicator series and entry signals once per dataset, then
      replays all X thresholds cleanly and fast.
    - Also tests `dual_dir` (1 per direction concurrently, for comparison) and
      tracks 1st-trade state (age, current R, peak R) at each 2nd-trade entry.
    - Live execution note: running 2 independent same-direction trades with
      separate stops/exits requires a hedging-enabled OANDA account.

Usage:
    python3 -m research.oanda_rule_based.second_trade_age_study
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from quantbrain.domain import OrderSide, Quote
from quantbrain.strategies.rule_based_trend import (
    MacdCross,
    RuleBasedEntryDecision,
    RuleBasedTrendContext,
    RuleBasedTrendEntries,
    current_macd_cross,
    infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    UptrendExitFamily,
)
from research.oanda_profile5.timeframe_sweep import _frame, aggregate
from research.oanda_rule_based.backtest import (
    HistoricalSnapshots,
    Pending,
    Position,
    _h4_indices,
    _latest_closed,
    _pnl,
    _prepare_scope,
    _scope_name,
)
from research.oanda_rule_based.review_threshold_variant import DATASETS, metrics

OUT = Path("artifacts/oanda_rule_based/second_trade_age_study")
AGE_GRID_HOURS: tuple[int, ...] = (0, 12, 24, 48, 72, 96, 120, 168)


@dataclass
class PreparedDataset:
    dataset: str
    instrument: str
    bid: pd.DataFrame
    ask: pd.DataFrame
    m15: pd.DataFrame
    m30: pd.DataFrame
    h4: pd.DataFrame
    common: pd.DatetimeIndex
    series: dict[str, HistoricalSnapshots]
    first: int
    end_ts: pd.Timestamp
    # Per-bar precomputed indices & entry signals (independent of open positions)
    bar_m15: list[int]
    bar_m30: list[int]
    bar_h4: list[int]
    bar_cur_h4: list[int]
    bar_scope: list[str]
    bar_p1: list[RuleBasedEntryDecision | None]
    bar_p2: list[RuleBasedEntryDecision | None]


def prepare_dataset(dataset: str) -> PreparedDataset:
    t0 = time.time()
    cfg = DATASETS[dataset]
    instrument = cfg["instrument"]
    bid, ask = _frame(cfg["m5"] / "m5_bid.csv.gz"), _frame(cfg["m5"] / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(cfg["m15"])
    m30 = aggregate(m15, 30)
    h4 = _frame(cfg["h4"])
    start_ts, end_ts = pd.Timestamp(cfg["start"], tz="UTC"), pd.Timestamp(cfg["end"], tz="UTC")
    warmup_start = start_ts - pd.Timedelta(days=400)
    bid = bid[(bid.index >= warmup_start) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warmup_start) & (ask.index < end_ts)]
    m15, m30, h4 = (f[(f.index >= warmup_start) & (f.index < end_ts)] for f in (m15, m30, h4))
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]

    series = {
        "M5": HistoricalSnapshots(bid, "M5"),
        "M15": HistoricalSnapshots(m15, "M15"),
        "M30": HistoricalSnapshots(m30, "M30"),
        "H4": HistoricalSnapshots(h4, "H4"),
    }
    _prepare_scope(series["M30"])
    first = max(260, int(common.searchsorted(start_ts, side="left")))

    entries = RuleBasedTrendEntries()
    trade_cross = compared_cross = MacdCross.UNCERTAIN

    bar_m15: list[int] = []
    bar_m30: list[int] = []
    bar_h4: list[int] = []
    bar_cur_h4: list[int] = []
    bar_scope: list[str] = []
    bar_p1: list[RuleBasedEntryDecision | None] = []
    bar_p2: list[RuleBasedEntryDecision | None] = []

    bid_closes = bid.close.to_numpy(dtype=float)
    ask_closes = ask.close.to_numpy(dtype=float)

    for base_index in range(first, len(common)):
        timestamp = common[base_index]
        if timestamp >= end_ts:
            break
        end_of_bar = timestamp + pd.Timedelta(minutes=5)
        m15_index = _latest_closed(m15.index, end_of_bar, 15)
        m30_index = _latest_closed(m30.index, end_of_bar, 30)
        current_h4, h4_index = _h4_indices(h4.index, end_of_bar)
        if min(m15_index, m30_index, h4_index) < 259:
            bar_m15.append(-1)
            bar_m30.append(-1)
            bar_h4.append(-1)
            bar_cur_h4.append(current_h4)
            bar_scope.append("H4")
            bar_p1.append(None)
            bar_p2.append(None)
            continue

        scope_name = _scope_name(series["M30"], m30_index)
        snap_m5 = series["M5"].snapshot(base_index)
        snap_m15 = series["M15"].snapshot(m15_index)
        snap_h4 = series["H4"].snapshot(h4_index)
        snap_scope = series["M30"].snapshot(m30_index) if scope_name == "M30" else snap_h4

        trade_cross = current_macd_cross(snap_m5, trade_cross)
        compared_cross = current_macd_cross(snap_m15, compared_cross)
        context = RuleBasedTrendContext(
            snap_m5,
            snap_m15,
            snap_scope,
            snap_h4,
            infer_recent_trend(snap_m5),
            trade_cross,
            compared_cross,
        )
        quote = Quote(instrument, end_of_bar.isoformat(), float(bid_closes[base_index]), float(ask_closes[base_index]))
        p1 = entries.profile1(context, quote)
        p2 = entries.profile2(context, quote)

        bar_m15.append(m15_index)
        bar_m30.append(m30_index)
        bar_h4.append(h4_index)
        bar_cur_h4.append(current_h4)
        bar_scope.append(scope_name)
        bar_p1.append(p1)
        bar_p2.append(p2)

    print(f"prepared {dataset} ({len(bar_m15):,} bars) in {time.time() - t0:.1f}s", flush=True)
    return PreparedDataset(
        dataset=dataset,
        instrument=instrument,
        bid=bid,
        ask=ask,
        m15=m15,
        m30=m30,
        h4=h4,
        common=common,
        series=series,
        first=first,
        end_ts=end_ts,
        bar_m15=bar_m15,
        bar_m30=bar_m30,
        bar_h4=bar_h4,
        bar_cur_h4=bar_cur_h4,
        bar_scope=bar_scope,
        bar_p1=bar_p1,
        bar_p2=bar_p2,
    )


def simulate_variant(
    prep: PreparedDataset,
    *,
    mode: str,
    min_age_hours: float = 0.0,
    units: float = 1000.0,
    slippage_pips_per_side: float = 0.1,
) -> pd.DataFrame:
    """Replay one portfolio-gating variant on a prepared dataset.

    Modes:
      - 'baseline': max 1 position/pending total (production netting).
      - 'same_dir': max 2 positions/pendings total; opposite direction blocked;
                    2nd same-direction allowed only when 1st open position has
                    age >= min_age_hours (and 0 pending orders).
      - 'dual_dir': max 1 per direction (P1 long + P2 short concurrently).
    """
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    positions: list[Position] = []
    pendings: list[Pending] = []
    last_activity_h4: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    slip = slippage_pips_per_side * 0.0001
    meta: dict[int, dict[str, Any]] = {}
    peak_r_by_pos: dict[int, float] = {}
    seq = 0

    bid_open = prep.bid.open.to_numpy(dtype=float)
    bid_high = prep.bid.high.to_numpy(dtype=float)
    bid_low = prep.bid.low.to_numpy(dtype=float)
    bid_close = prep.bid.close.to_numpy(dtype=float)
    ask_open = prep.ask.open.to_numpy(dtype=float)
    ask_high = prep.ask.high.to_numpy(dtype=float)
    ask_low = prep.ask.low.to_numpy(dtype=float)
    ask_close = prep.ask.close.to_numpy(dtype=float)

    def close_position(pos: Position, timestamp: pd.Timestamp, price: float, reason: str, current_h4: int) -> None:
        net = _pnl(pos, price, units)
        info = meta.pop(id(pos))
        peak_r = peak_r_by_pos.pop(id(pos), 0.0)
        results.append({
            **info,
            "profile": pos.profile,
            "side": pos.side.value,
            "entry_time": pos.entry_time,
            "exit_time": timestamp,
            "entry_price": pos.entry_price,
            "exit_price": price,
            "net_usd": net,
            "net_r": net / pos.initial_risk_usd,
            "initial_risk_usd": pos.initial_risk_usd,
            "holding_hours": (timestamp - pos.entry_time).total_seconds() / 3600.0,
            "peak_r": peak_r,
            "exit_reason": reason,
        })
        last_activity_h4[pos.profile] = current_h4

    def open_position(pos: Position, order_type: str, timestamp: pd.Timestamp) -> None:
        nonlocal seq
        seq += 1
        same = [p for p in positions if p.profile == pos.profile]
        if same:
            first_pos = same[0]
            first_age_h = (timestamp - first_pos.entry_time).total_seconds() / 3600.0
            first_cur_r = _pnl(first_pos, pos.entry_price, units) / first_pos.initial_risk_usd
            first_peak_r = peak_r_by_pos.get(id(first_pos), first_cur_r)
        else:
            first_age_h = float("nan")
            first_cur_r = float("nan")
            first_peak_r = float("nan")

        meta[id(pos)] = {
            "trade_seq": seq,
            "order_type": order_type,
            "slot_index": len(positions),
            "same_profile_open": int(bool(same)),
            "first_trade_age_h": first_age_h,
            "first_trade_cur_r": first_cur_r,
            "first_trade_peak_r": first_peak_r,
        }
        peak_r_by_pos[id(pos)] = 0.0
        positions.append(pos)

    def can_submit(profile: int, timestamp: pd.Timestamp) -> bool:
        total = len(positions) + len(pendings)
        if mode == "baseline":
            return total == 0
        if mode == "dual_dir":
            return not any(p.profile == profile for p in positions) and not any(
                p.decision.profile == profile for p in pendings
            )
        if mode == "same_dir":
            if total == 0:
                return True
            if total >= 2 or pendings:
                return False
            # Exactly 1 open position, 0 pendings
            open_pos = positions[0]
            if open_pos.profile != profile:
                return False
            age_h = (timestamp - open_pos.entry_time).total_seconds() / 3600.0
            return age_h >= min_age_hours
        raise ValueError(f"unknown mode: {mode}")

    for offset in range(len(prep.bar_m15)):
        m15_index = prep.bar_m15[offset]
        if m15_index < 0:
            continue
        base_index = prep.first + offset
        timestamp = prep.common[base_index]
        current_h4 = prep.bar_cur_h4[offset]

        bo, bh, bl, bc = bid_open[base_index], bid_high[base_index], bid_low[base_index], bid_close[base_index]
        ao, ah, al, ac = ask_open[base_index], ask_high[base_index], ask_low[base_index], ask_close[base_index]

        # 1. pending limit orders (Profile 2 sell limits)
        keep: list[Pending] = []
        for pend in pendings:
            if timestamp >= pend.expiry_time:
                continue
            if ah >= pend.decision.entry_price:
                fill = max(ao, pend.decision.entry_price) - slip
                risk = abs(pend.decision.stop_loss - fill) * units
                open_position(
                    Position(2, OrderSide.SELL, timestamp, current_h4, fill, pend.decision.stop_loss, pend.decision.take_profit, risk),
                    "LIMIT",
                    timestamp,
                )
            else:
                keep.append(pend)
        pendings = keep

        # 2. barriers
        survivors: list[Position] = []
        for pos in positions:
            if pos.side is OrderSide.BUY:
                if bl <= pos.stop_loss:
                    close_position(pos, timestamp, min(bo, pos.stop_loss) - slip, f"protective_stop:{pos.last_protection_reason}", current_h4)
                    continue
                if bh >= pos.take_profit:
                    close_position(pos, timestamp, max(bo, pos.take_profit) - slip, "take_profit", current_h4)
                    continue
            else:
                if ah >= pos.stop_loss:
                    close_position(pos, timestamp, max(ao, pos.stop_loss) + slip, f"protective_stop:{pos.last_protection_reason}", current_h4)
                    continue
                if al <= pos.take_profit:
                    close_position(pos, timestamp, min(ao, pos.take_profit) + slip, "take_profit", current_h4)
                    continue
            survivors.append(pos)
        positions = survivors

        # 3. family management (build snapshots lazily only when positions are open)
        if positions:
            m30_index = prep.bar_m30[offset]
            h4_index = prep.bar_h4[offset]
            scope_name = prep.bar_scope[offset]
            snap_m5 = prep.series["M5"].snapshot(base_index)
            snap_m15 = prep.series["M15"].snapshot(m15_index)
            snap_h4 = prep.series["H4"].snapshot(h4_index)
            snap_scope = prep.series["M30"].snapshot(m30_index) if scope_name == "M30" else snap_h4
            exit_context = ExitFamilyContext(snap_m5, snap_m15, snap_scope, snap_h4)

            survivors = []
            for pos in positions:
                is_buy = pos.side is OrderSide.BUY
                executable_close = bc if is_buy else ac
                profit = _pnl(pos, executable_close, units)
                cur_r = profit / pos.initial_risk_usd
                if cur_r > peak_r_by_pos.get(id(pos), 0.0):
                    peak_r_by_pos[id(pos)] = cur_r
                bars_open = max(0, current_h4 - pos.entry_h4_index)
                managed = ManagedPosition(
                    str(meta[id(pos)]["trade_seq"]),
                    prep.instrument,
                    pos.side,
                    73834 if pos.profile == 1 else 63834,
                    pos.entry_price,
                    bc,
                    profit,
                    pos.stop_loss,
                    pos.take_profit,
                    bars_open,
                )
                if pos.profile == 1:
                    decision = up_exit.evaluate(managed, exit_context)
                else:
                    decision, pos.track = down_exit.evaluate(managed, exit_context, pos.track)
                if decision is not None:
                    if decision.close_immediately:
                        close_position(pos, timestamp, executable_close - slip if is_buy else executable_close + slip, decision.reason, current_h4)
                        continue
                    pos.stop_loss = decision.stop_loss
                    pos.take_profit = decision.take_profit
                    pos.last_protection_reason = decision.reason
                survivors.append(pos)
            positions = survivors

        # 4. entries
        for decision in (prep.bar_p1[offset], prep.bar_p2[offset]):
            if decision is None or last_activity_h4.get(decision.profile) == current_h4:
                continue
            if not can_submit(decision.profile, timestamp):
                continue
            last_activity_h4[decision.profile] = current_h4
            if decision.order_type.value == "LIMIT":
                pendings.append(Pending(decision, timestamp, timestamp + pd.Timedelta(minutes=decision.expiration_minutes), current_h4))
            else:
                fill = (ac + slip) if decision.side is OrderSide.BUY else (bc - slip)
                risk = abs(decision.stop_loss - fill) * units
                open_position(
                    Position(decision.profile, decision.side, timestamp, current_h4, fill, decision.stop_loss, decision.take_profit, risk),
                    "MARKET",
                    timestamp,
                )
            break

    final_index = min(len(prep.common) - 1, int(prep.common.searchsorted(prep.end_ts, side="left") - 1))
    current_h4, _ = _h4_indices(prep.h4.index, prep.common[final_index] + pd.Timedelta(minutes=5))
    for pos in list(positions):
        raw = float(bid_close[final_index] if pos.side is OrderSide.BUY else ask_close[final_index])
        close_position(pos, prep.common[final_index], raw - slip if pos.side is OrderSide.BUY else raw + slip, "end_of_test", current_h4)
    return pd.DataFrame(results)


def summarize(label: str, df: pd.DataFrame) -> dict[str, Any]:
    m = metrics(df)
    second = df[df["same_profile_open"] == 1] if len(df) else df
    ordered = df.sort_values("exit_time") if len(df) else df
    cum_r = ordered["net_r"].cumsum() if len(df) else pd.Series(dtype=float)
    max_dd_r = float((cum_r.cummax().clip(lower=0.0) - cum_r).max()) if len(cum_r) else 0.0
    cum_usd = ordered["net_usd"].cumsum() if len(df) else pd.Series(dtype=float)
    dd_usd = float((cum_usd.cummax().clip(lower=0.0) - cum_usd).max()) if len(cum_usd) else 0.0
    net_r = float(df["net_r"].sum()) if len(df) else 0.0
    net_usd = float(m["net_usd"])
    return {
        "variant": label,
        "trades": int(m["trades"]),
        "second_trades": int(len(second)),
        "second_wins": int((second["net_usd"] > 0).sum()) if len(second) else 0,
        "second_net_usd": round(float(second["net_usd"].sum()), 2) if len(second) else 0.0,
        "second_net_r": round(float(second["net_r"].sum()), 2) if len(second) else 0.0,
        "win_rate": round(float(m["win_rate"]), 4),
        "pf": round(float(m["pf"]), 3),
        "net_usd": round(net_usd, 2),
        "max_dd_usd": round(dd_usd, 2),
        "usd_per_dd": round(net_usd / dd_usd, 3) if dd_usd > 0 else 0.0,
        "net_r": round(net_r, 2),
        "max_dd_r": round(max_dd_r, 2),
        "r_per_dd": round(net_r / max_dd_r, 3) if max_dd_r > 0 else 0.0,
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    datasets = ("eurusd_2019_2026", "eurusd_2015_2019")
    all_summary: dict[str, list[dict[str, Any]]] = {}

    for ds in datasets:
        prep = prepare_dataset(ds)
        rows: list[dict[str, Any]] = []
        base_df = simulate_variant(prep, mode="baseline")
        base_df.to_csv(OUT / f"{ds}_baseline.csv.gz", index=False, compression="gzip")
        rows.append(summarize("baseline (1 trade)", base_df))

        for hours in AGE_GRID_HOURS:
            df = simulate_variant(prep, mode="same_dir", min_age_hours=float(hours))
            df.to_csv(OUT / f"{ds}_same_dir_{hours}h.csv.gz", index=False, compression="gzip")
            rows.append(summarize(f"same_dir >= {hours}h", df))

        dual_df = simulate_variant(prep, mode="dual_dir")
        dual_df.to_csv(OUT / f"{ds}_dual_dir.csv.gz", index=False, compression="gzip")
        rows.append(summarize("dual_dir (1 per dir)", dual_df))

        all_summary[ds] = rows
        print(f"\n=== {ds} ===", flush=True)
        print(pd.DataFrame(rows).to_string(index=False), flush=True)

        # Breakdown of 2nd trades for 0h and 24h by 1st-trade state
        for hours in (0, 24, 48):
            df = pd.read_csv(OUT / f"{ds}_same_dir_{hours}h.csv.gz")
            sec = df[df["same_profile_open"] == 1]
            if len(sec):
                pulled_back = sec[(sec["first_trade_peak_r"] >= 1.0) & (sec["first_trade_cur_r"] < sec["first_trade_peak_r"] * 0.5)]
                in_profit = sec[sec["first_trade_cur_r"] > 0]
                in_loss = sec[sec["first_trade_cur_r"] <= 0]
                print(
                    f"  [{ds} same_dir>={hours}h] 2nd trades={len(sec)}: "
                    f"mean_r={sec['net_r'].mean():.3f}, win_rate={(sec['net_r']>0).mean():.3f} | "
                    f"1st_in_profit(n={len(in_profit)}): sum_r={in_profit['net_r'].sum():.2f}, mean_r={in_profit['net_r'].mean() if len(in_profit) else 0:.3f} | "
                    f"1st_in_loss(n={len(in_loss)}): sum_r={in_loss['net_r'].sum():.2f}, mean_r={in_loss['net_r'].mean() if len(in_loss) else 0:.3f} | "
                    f"1st_pulled_back(n={len(pulled_back)}): sum_r={pulled_back['net_r'].sum():.2f}, mean_r={pulled_back['net_r'].mean() if len(pulled_back) else 0:.3f}",
                    flush=True,
                )

    (OUT / "summary.json").write_text(json.dumps(all_summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
