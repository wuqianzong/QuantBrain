"""P1/P2 exit-overlay research harness (python -m research.oanda_rule_based.exit_overlay_harness DATASET).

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

DATASETS = {
    "eurusd_2020_2025": dict(instrument="EUR_USD", m5=ROOT / "artifacts/oanda_rule_based/raw", m15=ROOT / "artifacts/oanda_profile5/raw/m15_bid.csv.gz",
                             h4=ROOT / "artifacts/oanda_profile5/raw/h4_bid.csv.gz", start="2020-01-01", end="2025-11-01"),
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

    def close_position(timestamp, price, reason):
        nonlocal position
        assert position is not None
        net = _pnl(position, price, units)
        results.append({"trade_seq": trade_seq, "profile": position.profile, "side": position.side.value,
                        "entry_time": position.entry_time, "exit_time": timestamp, "entry_price": position.entry_price,
                        "exit_price": price, "net_usd": net, "net_r": net / position.initial_risk_usd,
                        "initial_risk_usd": position.initial_risk_usd, "max_profit_r": max_profit_r,
                        "holding_hours": (timestamp - position.entry_time).total_seconds() / 3600.0, "exit_reason": reason})
        last_activity_h4[position.profile] = current_h4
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
                pending = None

        if position is not None:
            if position.side is OrderSide.BUY:
                if float(bid_bar.low) <= position.stop_loss:
                    close_position(timestamp, min(float(bid_bar.open), position.stop_loss) - slip, f"protective_stop:{position.last_protection_reason}")
                elif float(bid_bar.high) >= position.take_profit:
                    close_position(timestamp, max(float(bid_bar.open), position.take_profit) - slip, "take_profit")
            else:
                if float(ask_bar.high) >= position.stop_loss:
                    close_position(timestamp, max(float(ask_bar.open), position.stop_loss) + slip, f"protective_stop:{position.last_protection_reason}")
                elif float(ask_bar.low) <= position.take_profit:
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
            if use_dynamic_exits:
                exit_context = ExitFamilyContext(
                    snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"],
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

        if position is not None or pending is not None:
            continue
        quote = Quote(instrument, end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
        for evaluator in (entries.profile1, entries.profile2):
            decision = evaluator(context, quote)
            if decision is None or last_activity_h4.get(decision.profile) == current_h4:
                continue
            last_activity_h4[decision.profile] = current_h4
            if decision.order_type.value == "LIMIT":
                pending = Pending(decision, timestamp, timestamp + pd.Timedelta(minutes=decision.expiration_minutes), current_h4)
            else:
                fill = (float(ask_bar.close) + slip) if decision.side is OrderSide.BUY else (float(bid_bar.close) - slip)
                risk = abs(decision.stop_loss - fill) * units
                open_position(Position(decision.profile, decision.side, timestamp, current_h4, fill, decision.stop_loss, decision.take_profit, risk))
            break

    if position is not None:
        final_index = min(len(common) - 1, int(common.searchsorted(end_ts, side="left") - 1))
        final_bar = bid.iloc[final_index] if position.side is OrderSide.BUY else ask.iloc[final_index]
        raw = float(final_bar.close)
        current_h4, _ = _h4_indices(h4.index, common[final_index] + pd.Timedelta(minutes=5))
        close_position(common[final_index], raw - slip if position.side is OrderSide.BUY else raw + slip, "end_of_test")
    return pd.DataFrame(results), pd.DataFrame(paths)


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


if __name__ == "__main__":
    import json, time
    ds = sys.argv[1] if len(sys.argv) > 1 else "eurusd_2020_2025"
    t0 = time.time()
    trades, paths = simulate(ds, Overlay(), record_paths=True)
    out = ROOT / "artifacts" / "oanda_rule_based_oos" / "reports" / "exit_overlay_study"
    out.mkdir(exist_ok=True)
    trades.to_csv(out / f"baseline_{ds}.csv.gz", index=False, compression="gzip")
    paths.to_csv(out / f"paths_{ds}.csv.gz", index=False, compression="gzip")
    print(ds, json.dumps(metrics(trades), indent=0), f"{time.time()-t0:.0f}s", flush=True)
