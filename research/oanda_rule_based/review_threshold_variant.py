"""[Fable review 2026-09-16, research-only] P1/P2 exit-overlay research harness (python -m research.oanda_rule_based.exit_overlay_harness DATASET).

The entry rules (RuleBasedTrendEntries) and both exit families are imported
unchanged. This copy of the replay adds (a) parametric data paths so the same
replay runs on other periods/instruments, (b) a per-M5-bar path record for each
trade, and (c) optional exit overlays that may only tighten stops or close
early, applied AFTER the family decision.  Overlay parameters are fixed; no
search is performed inside the harness.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from quantbrain.domain import OrderSide, Quote  # noqa: E402
from quantbrain.strategies.rule_based_trend import (  # noqa: E402
    MacdCross, RuleBasedTrendContext, RuleBasedTrendEntries, current_macd_cross, infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (  # noqa: E402
    DowntrendExitFamily, ExitFamilyContext, ManagedPosition, SellProfitTrack,
    UptrendExitFamily,
)
from research.oanda_rule_based.backtest import (  # noqa: E402
    HistoricalSnapshots, Pending, Position, _h4_indices, _latest_closed, _pnl, _prepare_scope, _scope_name,
)
from research.oanda_profile5.timeframe_sweep import _frame, aggregate  # noqa: E402
import numpy as np  # noqa: E402
import quantbrain.strategies.rule_based_trend as _rbt  # noqa: E402
_ORIGINAL_IDENTIFY_ENTRY = _rbt._identify_entry

DATASETS = {
    "eurusd_2020_2025": dict(instrument="EUR_USD", m5=ROOT / "artifacts/oanda_rule_based/raw", m15=ROOT / "artifacts/oanda_profile5/raw/m15_bid.csv.gz",
                             h4=ROOT / "artifacts/oanda_profile5/raw/h4_bid.csv.gz", start="2020-01-01", end="2025-11-01"),
    "eurusd_2019_2026": dict(instrument="EUR_USD", m5=ROOT / "artifacts/oanda_rule_based/raw", m15=ROOT / "artifacts/oanda_profile5/raw/m15_bid.csv.gz",
                             h4=ROOT / "artifacts/oanda_profile5/raw/h4_bid.csv.gz", start="2019-01-01", end="2026-09-04"),
    "eurusd_2015_2019": dict(instrument="EUR_USD", m5=ROOT / "artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw", m15=ROOT / "artifacts/oanda_profile5/raw/m15_bid.csv.gz",
                             h4=ROOT / "artifacts/oanda_profile5/raw/h4_bid.csv.gz", start="2015-04-01", end="2019-01-01"),
    "gbpusd_2020_2025": dict(instrument="GBP_USD", m5=ROOT / "artifacts/oanda_rule_based_oos/gbpusd/raw", m15=ROOT / "artifacts/oanda_profile5_gbpusd/raw/m15_bid.csv.gz",
                             h4=ROOT / "artifacts/oanda_rule_based_oos/gbpusd/raw/h4_bid.csv.gz", start="2020-01-01", end="2025-11-01"),
    "audusd_2020_2025": dict(instrument="AUD_USD", m5=ROOT / "artifacts/oanda_rule_based_oos/audusd/raw", m15=ROOT / "artifacts/oanda_profile5_audusd/raw/m15_bid.csv.gz",
                             h4=ROOT / "artifacts/oanda_rule_based_oos/audusd/raw/h4_bid.csv.gz", start="2020-01-01", end="2025-11-01"),
}


@dataclass
class Overlay:
    """All parameters fixed up front. Any None disables that rule."""
    name: str = "baseline"
    time_stop_h4_bars: int | None = None        # close if open > N H4 bars and profit <= 0
    breakeven_at_r: float | None = None         # once profit >= X R, stop floor at entry (+/- spread)
    trail_atr: float | None = None              # once profit >= trail_from_r, stop floor = best close -/+ trail_atr * H4 ATR
    trail_from_r: float = 3.0
    giveback_from_r: float | None = None        # once max profit >= X R, close when profit <= giveback_keep * max
    giveback_keep: float = 0.5
    never_loosen: bool = False                  # family decision may never move the stop away from price
    initial_stop_cap: bool = False              # stop never worse than the entry stop
    mql_integer_bar_division: bool = False      # literal MQL int/int age steps instead of fractions
    r_threshold_scale: float | None = None      # if set: exit-family risk_multiplier = initial_risk_usd / scale (thresholds become R-denominated)
    ignore_take_profit: bool = False            # if True: the take-profit barrier is never executed
    placebo_q: float | None = None              # if set: replace the M5/M15 trigger (_identify_entry) with a Bernoulli(q) draw per H4-eligible bar
    placebo_seed: int = 1
    placebo_profiles: tuple[int, ...] = (1, 2)  # which profiles get the placebo trigger; others keep the real M5/M15 trigger
    reenter_same_h4: bool = False               # if True: an exit does not block a same-profile re-entry in the same H4 bar
    drop_m5_macd: bool = False                  # GPT-6 "relax": remove the M5 MACD-state requirement from _identify_entry
    exit_clock_min: int | None = None           # GPT-6 "clock15": evaluate the exit family only on M5 bars whose END minute % clock == phase
    exit_clock_phase: int = 0
    reverse_after_stop: bool = False            # after a protective-stop exit with net_r <= reverse_min_loss, open the opposite direction next bar
    reverse_min_loss: float = -0.5
    reverse_trail_atr: float = 3.0              # reverse position: stop 1.5 x H4 ATR, chandelier trail, max bars, no family management
    reverse_max_bars: int = 2880                # 10 days of M5 bars
    reverse_yield: bool = False                 # if True: a P1/P2 entry signal closes the reverse position at market and proceeds (P1/P2 priority)
    reverse_family: bool = False                # reversal is a real Position managed by the rule-based exit family of its own direction
    reverse_same_dir: str = "keep"              # when a P1/P2 signal fires in the SAME direction as an open family-managed reversal: keep | replace


def simulate(dataset: str, overlay: Overlay, units: float = 1000.0, slippage_pips_per_side: float = 0.1,
             use_dynamic_exits: bool = True, record_paths: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    cfg = DATASETS[dataset]
    instrument = cfg["instrument"]
    bid, ask = _frame(cfg["m5"] / "m5_bid.csv.gz"), _frame(cfg["m5"] / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(cfg["m15"])
    m30 = aggregate(m15, 30)
    h4 = _frame(cfg["h4"])
    entries = RuleBasedTrendEntries()
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    trade_cross = compared_cross = MacdCross.UNCERTAIN
    position: Position | None = None
    pending: Pending | None = None
    last_activity_h4: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    paths: list[dict[str, Any]] = []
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
    # overlay state
    best_price = 0.0
    max_profit_r = 0.0
    trade_seq = 0
    profit_r = 0.0
    rng = np.random.default_rng(overlay.placebo_seed)
    real_identify_entry = _rbt._identify_entry
    def relaxed_identify_entry(ctx):
        compared_cross = ctx.compared_macd_cross or _rbt.current_macd_cross(ctx.compared)
        recent = ctx.recent_trend or _rbt.infer_recent_trend(ctx.trade)
        c = ctx.compared; TD = _rbt.TrendDirection; MC = _rbt.MacdCross
        if (compared_cross in {MC.DOWN, MC.POTENTIAL_TOP} and recent == "downtrend" and _rbt._trend(c, "sma_25_trend", 0) is TD.DOWNWARD
                and _rbt._trend(c, "histogram_trend", 0) is TD.DOWNWARD and _rbt._value(c, "macd", -1) < _rbt._value(c, "macd_signal", -1)
                and _rbt._value(c, "ma_5", -1) < _rbt._value(c, "sma_25", -1)):
            return OrderSide.SELL
        if (compared_cross in {MC.UP, MC.POTENTIAL_BOTTOM} and recent == "uptrend" and _rbt._trend(c, "sma_25_trend", 0) is TD.UPWARD
                and _rbt._trend(c, "histogram_trend", 0) is TD.UPWARD and _rbt._value(c, "macd", -1) > _rbt._value(c, "macd_signal", -1)
                and _rbt._value(c, "ma_5", -1) > _rbt._value(c, "sma_25", -1)):
            return OrderSide.BUY
        return None
    if overlay.drop_m5_macd:
        _rbt._identify_entry = relaxed_identify_entry
        real_identify_entry = relaxed_identify_entry   # so the per-evaluation restore keeps the relaxed rule active
    blocked: list[dict[str, Any]] = []
    blocked_seen: dict[int, int] = {}
    order_types: dict[int, str] = {}
    rev: dict | None = None          # active reverse position
    rev_pending: dict | None = None  # to be opened at next bar
    rev_results: list[dict[str, Any]] = []

    def close_position(timestamp, price, reason):
        nonlocal position, rev_pending
        assert position is not None
        net = _pnl(position, price, units)
        results.append({"trade_seq": trade_seq, "profile": position.profile, "side": position.side.value,
                        "entry_time": position.entry_time, "exit_time": timestamp, "entry_price": position.entry_price,
                        "exit_price": price, "net_usd": net, "net_r": net / position.initial_risk_usd,
                        "initial_risk_usd": position.initial_risk_usd, "max_profit_r": max_profit_r,
                        "holding_hours": (timestamp - position.entry_time).total_seconds() / 3600.0, "exit_reason": reason,
                        "order_type": order_types.get(trade_seq, "?")})
        if not overlay.reenter_same_h4:
            last_activity_h4[position.profile] = current_h4
        if overlay.reverse_after_stop and reason.startswith("protective_stop") and (net / position.initial_risk_usd) <= overlay.reverse_min_loss:
            rev_pending = {"side": (OrderSide.SELL if position.side is OrderSide.BUY else OrderSide.BUY), "from_profile": position.profile}
        if overlay.reverse_family and reason.startswith("protective_stop") and (net / position.initial_risk_usd) <= overlay.reverse_min_loss and not getattr(position, "is_reverse", False):
            rev_pending = {"side": (OrderSide.SELL if position.side is OrderSide.BUY else OrderSide.BUY), "from_profile": position.profile}
        position = None

    def open_position(pos: Position):
        nonlocal position, best_price, max_profit_r, trade_seq
        position = pos
        trade_seq += 1
        best_price = pos.entry_price
        max_profit_r = 0.0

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

        if pending is not None:
            if timestamp >= pending.expiry_time:
                pending = None
            elif float(ask_bar.high) >= pending.decision.entry_price:
                fill = max(float(ask_bar.open), pending.decision.entry_price) - slip
                risk = abs(pending.decision.stop_loss - fill) * units
                open_position(Position(2, OrderSide.SELL, timestamp, current_h4, fill, pending.decision.stop_loss, pending.decision.take_profit, risk))
                order_types[trade_seq] = "LIMIT"
                pending = None

        if overlay.reverse_family and rev_pending is not None:
            if position is None and pending is None:
                h4_atr_now = float(snapshots["H4"]["atr"][-1]); sd = rev_pending["side"]
                if sd is OrderSide.BUY:
                    fill = float(ask_bar.close) + slip; stp = fill - 1.5 * h4_atr_now; tp = fill + 0.05; prof = 1
                else:
                    fill = float(bid_bar.close) - slip; stp = fill + 1.5 * h4_atr_now; tp = fill - 0.02; prof = 2
                newpos = Position(prof, sd, timestamp, current_h4, fill, stp, tp, abs(stp - fill) * units)
                newpos.is_reverse = True; newpos.from_profile = rev_pending["from_profile"]
                open_position(newpos); order_types[trade_seq] = f"REVERSE_P{rev_pending['from_profile']}"
            rev_pending = None
        if overlay.reverse_after_stop:
            h4_atr_now = float(snapshots["H4"]["atr"][-1])
            if rev_pending is not None and rev is None and position is None:
                if rev_pending["side"] is OrderSide.BUY:
                    ep = float(ask_bar.close) + slip; stp = ep - 1.5 * h4_atr_now
                else:
                    ep = float(bid_bar.close) - slip; stp = ep + 1.5 * h4_atr_now
                rev = {"side": rev_pending["side"], "entry_time": timestamp, "entry": ep, "stop": stp, "risk": abs(ep - stp) * units, "best": ep, "bars": 0, "from_profile": rev_pending["from_profile"]}
                rev_pending = None
            elif rev_pending is not None and (rev is not None or position is not None):
                rev_pending = None
            if rev is not None:
                rev["bars"] += 1; done = None
                if rev["side"] is OrderSide.BUY:
                    if float(bid_bar.low) <= rev["stop"]: done = (min(float(bid_bar.open), rev["stop"]) - slip, "rev_stop")
                    elif rev["bars"] >= overlay.reverse_max_bars: done = (float(bid_bar.close) - slip, "rev_time")
                    else:
                        rev["best"] = max(rev["best"], float(bid_bar.close)); rev["stop"] = max(rev["stop"], rev["best"] - overlay.reverse_trail_atr * h4_atr_now)
                else:
                    if float(ask_bar.high) >= rev["stop"]: done = (max(float(ask_bar.open), rev["stop"]) + slip, "rev_stop")
                    elif rev["bars"] >= overlay.reverse_max_bars: done = (float(ask_bar.close) + slip, "rev_time")
                    else:
                        rev["best"] = min(rev["best"], float(ask_bar.close)); rev["stop"] = min(rev["stop"], rev["best"] + overlay.reverse_trail_atr * h4_atr_now)
                if done is not None:
                    px, why = done; d = 1.0 if rev["side"] is OrderSide.BUY else -1.0; net = d * (px - rev["entry"]) * units
                    trade_seq += 1
                    results.append({"trade_seq": trade_seq, "profile": 9, "side": rev["side"].value, "entry_time": rev["entry_time"], "exit_time": timestamp, "entry_price": rev["entry"],
                                    "exit_price": px, "net_usd": net, "net_r": net / rev["risk"], "initial_risk_usd": rev["risk"], "max_profit_r": float("nan"),
                                    "holding_hours": (timestamp - rev["entry_time"]).total_seconds() / 3600.0, "exit_reason": why, "order_type": f"REVERSE_P{rev['from_profile']}"})
                    rev = None
        if position is not None:
            if position.side is OrderSide.BUY:
                if float(bid_bar.low) <= position.stop_loss:
                    close_position(timestamp, min(float(bid_bar.open), position.stop_loss) - slip, f"protective_stop:{position.last_protection_reason}")
                elif not overlay.ignore_take_profit and float(bid_bar.high) >= position.take_profit:
                    close_position(timestamp, max(float(bid_bar.open), position.take_profit) - slip, "take_profit")
            else:
                if float(ask_bar.high) >= position.stop_loss:
                    close_position(timestamp, max(float(ask_bar.open), position.stop_loss) + slip, f"protective_stop:{position.last_protection_reason}")
                elif not overlay.ignore_take_profit and float(ask_bar.low) <= position.take_profit:
                    close_position(timestamp, min(float(ask_bar.open), position.take_profit) + slip, "take_profit")

        if position is not None:
            is_buy = position.side is OrderSide.BUY
            executable_close = float(bid_bar.close if is_buy else ask_bar.close)
            profit = _pnl(position, executable_close, units)
            profit_r = profit / position.initial_risk_usd
            best_price = max(best_price, executable_close) if is_buy else min(best_price, executable_close)
            max_profit_r = max(max_profit_r, profit_r)
            h4_atr = float(snapshots["H4"]["atr"][-1])
            bars_open = max(0, current_h4 - position.entry_h4_index)
            stop_before = position.stop_loss
            clock_ok = overlay.exit_clock_min is None or (end_of_bar.minute % overlay.exit_clock_min) == overlay.exit_clock_phase
            if use_dynamic_exits and clock_ok:
                exit_context = ExitFamilyContext(
                    snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"],
                    risk_multiplier=(position.initial_risk_usd / overlay.r_threshold_scale) if overlay.r_threshold_scale else 1.0,
                    mql_integer_bar_division=overlay.mql_integer_bar_division,
                )
                managed = ManagedPosition(str(len(results) + 1), instrument, position.side, 73834 if position.profile == 1 else 63834,
                                          position.entry_price, float(bid_bar.close), profit, position.stop_loss, position.take_profit, bars_open)
                if position.profile == 1:
                    decision = up_exit.evaluate(managed, exit_context)
                else:
                    decision, position.track = down_exit.evaluate(managed, exit_context, position.track)
                if decision is not None:
                    if decision.close_immediately:
                        close_position(timestamp, executable_close - slip if is_buy else executable_close + slip, decision.reason)
                    else:
                        new_stop = decision.stop_loss
                        if overlay.never_loosen:
                            new_stop = max(new_stop, position.stop_loss) if is_buy else min(new_stop, position.stop_loss)
                        position.stop_loss = new_stop
                        position.take_profit = decision.take_profit
                        position.last_protection_reason = decision.reason
            if position is not None:
                # ---- overlays: only tighten or close
                spread = float(ask_bar.close) - float(bid_bar.close)
                floor = None
                if overlay.breakeven_at_r is not None and max_profit_r >= overlay.breakeven_at_r:
                    floor = position.entry_price + spread if is_buy else position.entry_price - spread
                if overlay.trail_atr is not None and max_profit_r >= overlay.trail_from_r:
                    t = best_price - overlay.trail_atr * h4_atr if is_buy else best_price + overlay.trail_atr * h4_atr
                    floor = t if floor is None else (max(floor, t) if is_buy else min(floor, t))
                if overlay.initial_stop_cap:
                    cap = position.entry_price - position.initial_risk_usd / units if is_buy else position.entry_price + position.initial_risk_usd / units
                    floor = cap if floor is None else (max(floor, cap) if is_buy else min(floor, cap))
                if floor is not None:
                    position.stop_loss = max(position.stop_loss, floor) if is_buy else min(position.stop_loss, floor)
                close_reason = None
                if overlay.time_stop_h4_bars is not None and bars_open > overlay.time_stop_h4_bars and profit <= 0:
                    close_reason = "overlay_time_stop"
                if overlay.giveback_from_r is not None and max_profit_r >= overlay.giveback_from_r and profit_r <= overlay.giveback_keep * max_profit_r:
                    close_reason = "overlay_giveback"
                if record_paths:
                    paths.append({"trade_seq": trade_seq, "time": timestamp, "bid_close": float(bid_bar.close), "ask_close": float(ask_bar.close),
                                  "bid_low": float(bid_bar.low), "bid_high": float(bid_bar.high), "ask_low": float(ask_bar.low), "ask_high": float(ask_bar.high),
                                  "stop": position.stop_loss, "stop_before_overlay": stop_before, "target": position.take_profit, "profit_r": profit_r,
                                  "max_profit_r": max_profit_r, "bars_open": bars_open, "h4_atr": h4_atr})
                if close_reason is not None:
                    close_position(timestamp, executable_close - slip if is_buy else executable_close + slip, close_reason)

        if (position is not None or pending is not None) and overlay.placebo_q is not None:
            continue
        if overlay.reverse_family and position is not None and getattr(position, "is_reverse", False) and pending is None:
            q4 = Quote(instrument, end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close)); fired = None
            for evaluator in (entries.profile1, entries.profile2):
                d4 = evaluator(context, q4)
                if d4 is not None and last_activity_h4.get(d4.profile) != current_h4:
                    fired = d4; break
            if fired is not None and (fired.side is not position.side or overlay.reverse_same_dir == "replace"):
                px = (float(bid_bar.close) - slip) if position.side is OrderSide.BUY else (float(ask_bar.close) + slip)
                closed_profile = position.profile
                close_position(timestamp, px, "reverse_closed_by_signal:" + ("opposite" if fired.side is not position.side else "same"))
                last_activity_h4.pop(closed_profile, None)   # the reversal's close must not block the replacing P1/P2 entry this H4 bar
                # fall through to the normal entry loop below (position is now None)
            else:
                continue
        if rev is not None and not overlay.reverse_yield:
            continue
        if rev is not None and overlay.reverse_yield:
            q3 = Quote(instrument, end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
            fired = False
            for evaluator in (entries.profile1, entries.profile2):
                d3 = evaluator(context, q3)
                if d3 is not None and last_activity_h4.get(d3.profile) != current_h4:
                    fired = True; break
            if not fired:
                continue
            px = (float(bid_bar.close) - slip) if rev["side"] is OrderSide.BUY else (float(ask_bar.close) + slip)
            d = 1.0 if rev["side"] is OrderSide.BUY else -1.0; net = d * (px - rev["entry"]) * units; trade_seq += 1
            results.append({"trade_seq": trade_seq, "profile": 9, "side": rev["side"].value, "entry_time": rev["entry_time"], "exit_time": timestamp, "entry_price": rev["entry"],
                            "exit_price": px, "net_usd": net, "net_r": net / rev["risk"], "initial_risk_usd": rev["risk"], "max_profit_r": float("nan"),
                            "holding_hours": (timestamp - rev["entry_time"]).total_seconds() / 3600.0, "exit_reason": "rev_yield", "order_type": f"REVERSE_P{rev['from_profile']}"})
            rev = None
        if position is not None or pending is not None:
            q2 = Quote(instrument, end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
            for evaluator in (entries.profile1, entries.profile2):
                d2 = evaluator(context, q2)
                if d2 is None or blocked_seen.get(d2.profile) == current_h4:
                    continue
                blocked_seen[d2.profile] = current_h4
                blocked.append({"time": timestamp, "profile": d2.profile, "blocked_by": ("position" if position is not None else "pending"),
                                "open_profile": (position.profile if position is not None else 2), "open_profit_r": (profit_r if position is not None else float("nan")),
                                "order_type": d2.order_type.value})
            continue
        quote = Quote(instrument, end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
        for evaluator, placebo_side in ((entries.profile1, OrderSide.BUY), (entries.profile2, OrderSide.SELL)):
            if overlay.placebo_q is not None and (1 if placebo_side is OrderSide.BUY else 2) in overlay.placebo_profiles:
                q_ = overlay.placebo_q
                _rbt._identify_entry = (lambda _ctx, _s=placebo_side, _q=q_: _s if rng.random() < _q else None)
            try:
                decision = evaluator(context, quote)
            finally:
                _rbt._identify_entry = real_identify_entry
            if decision is None or last_activity_h4.get(decision.profile) == current_h4:
                continue
            last_activity_h4[decision.profile] = current_h4
            if decision.order_type.value == "LIMIT":
                pending = Pending(decision, timestamp, timestamp + pd.Timedelta(minutes=decision.expiration_minutes), current_h4)
            else:
                fill = (float(ask_bar.close) + slip) if decision.side is OrderSide.BUY else (float(bid_bar.close) - slip)
                risk = abs(decision.stop_loss - fill) * units
                open_position(Position(decision.profile, decision.side, timestamp, current_h4, fill, decision.stop_loss, decision.take_profit, risk))
                order_types[trade_seq] = "MARKET"
            break

    if position is not None:
        final_index = min(len(common) - 1, int(common.searchsorted(end_ts, side="left") - 1))
        final_bar = bid.iloc[final_index] if position.side is OrderSide.BUY else ask.iloc[final_index]
        raw = float(final_bar.close)
        current_h4, _ = _h4_indices(h4.index, common[final_index] + pd.Timedelta(minutes=5))
        close_position(common[final_index], raw - slip if position.side is OrderSide.BUY else raw + slip, "end_of_test")
    _rbt._identify_entry = _ORIGINAL_IDENTIFY_ENTRY
    return pd.DataFrame(results), pd.DataFrame(paths), pd.DataFrame(blocked)


def metrics(frame: pd.DataFrame) -> dict[str, Any]:
    if frame.empty:
        return {"trades": 0}
    pnl = frame.net_usd.astype(float)
    r = frame.net_r.astype(float)
    gains, losses = float(pnl[pnl > 0].sum()), float(-pnl[pnl < 0].sum())
    eq = r.cumsum()
    dd = eq - eq.cummax()
    return {"trades": int(len(frame)), "win_rate": float((pnl > 0).mean()), "pf": gains / losses if losses else 99.9,
            "net_usd": float(pnl.sum()), "net_r": float(r.sum()), "mean_r": float(r.mean()), "sd_r": float(r.std(ddof=1)) if len(r) > 1 else 0.0,
            "t_stat": float(r.mean() / r.std(ddof=1) * len(r) ** 0.5) if len(r) > 1 and r.std(ddof=1) > 0 else 0.0,
            "max_dd_r": float(-dd.min()), "avg_hours": float(frame.holding_hours.mean())}


VARIANTS = {
    "baseline": Overlay("baseline"),
    "rscale": Overlay("rscale", r_threshold_scale=4.25),
    "rtrue": Overlay("rtrue", r_threshold_scale=1.0),
    "notp": Overlay("notp", ignore_take_profit=True),
    "placebo_always": Overlay("placebo_always", placebo_q=1.0),
    "placebo_sparse_s1": Overlay("placebo_sparse_s1", placebo_q=0.002, placebo_seed=1),
    "placebo_sparse_s2": Overlay("placebo_sparse_s2", placebo_q=0.002, placebo_seed=2),
    "reenter": Overlay("reenter", reenter_same_h4=True),
    "placebo_p1_only": Overlay("placebo_p1_only", placebo_q=1.0, placebo_profiles=(1,)),
    "gpt6_conservative": Overlay("gpt6_conservative", drop_m5_macd=True, exit_clock_min=15, exit_clock_phase=0),
    "gpt6_clock15_only": Overlay("gpt6_clock15_only", exit_clock_min=15, exit_clock_phase=0),
    "gpt6_relax_only": Overlay("gpt6_relax_only", drop_m5_macd=True),
    "gpt6_conservative_phase5": Overlay("gpt6_conservative_phase5", drop_m5_macd=True, exit_clock_min=15, exit_clock_phase=5),
    "gpt6_conservative_phase10": Overlay("gpt6_conservative_phase10", drop_m5_macd=True, exit_clock_min=15, exit_clock_phase=10),
    "reverse_after_stop": Overlay("reverse_after_stop", reverse_after_stop=True),
    "reverse_after_stop_2d": Overlay("reverse_after_stop_2d", reverse_after_stop=True, reverse_max_bars=576),
    "reverse_yield": Overlay("reverse_yield", reverse_after_stop=True, reverse_yield=True),
    "reverse_yield_2d": Overlay("reverse_yield_2d", reverse_after_stop=True, reverse_yield=True, reverse_max_bars=576),
    "reverse_family_keep": Overlay("reverse_family_keep", reverse_family=True, reverse_same_dir="keep"),
    "reverse_family_replace": Overlay("reverse_family_replace", reverse_family=True, reverse_same_dir="replace"),
}

if __name__ == "__main__":
    import json, time
    ds, name = sys.argv[1], sys.argv[2]
    out = Path(sys.argv[3])
    out.mkdir(exist_ok=True, parents=True)
    t0 = time.time()
    trades, paths, blocked = simulate(ds, VARIANTS[name], record_paths=False)
    trades.to_csv(out / f"{name}_{ds}.csv.gz", index=False, compression="gzip")
    blocked.to_csv(out / f"blocked_{name}_{ds}.csv.gz", index=False, compression="gzip")
    print(ds, name, json.dumps(metrics(trades)), f"{time.time()-t0:.0f}s", flush=True)
