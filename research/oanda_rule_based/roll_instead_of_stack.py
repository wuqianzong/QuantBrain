"""Untested idea from Fable's review: instead of blocking a fresh same-profile
signal while a position is open (current production behavior) or blindly
stacking a second position (tested separately -- mostly same-profile
correlated risk, roughly doubles drawdown for weak added-trade quality),
ROLL: if the open position is near-flat when the fresh signal arrives, close
it at market and open the new signal instead. Exposure never exceeds one
slot -- this is not stacking, it's swapping a stale/undecided position for a
fresher one. Clear winners and clear losers are left alone (handled by the
existing, already-validated rule-managed exit); only the near-flat band is
eligible for a roll, matching Fable's own finding that the median open-trade
R at the moment a signal gets blocked is +0.02 to +0.04 -- i.e. most blocked
signals arrive while the open position is already near breakeven, not while
it's a genuine winner.

ROLL_BAND_R: |profit_r| <= this threshold makes a position roll-eligible.

Run: python -m research.oanda_rule_based.roll_instead_of_stack DATASET [band]
"""
from __future__ import annotations

import sys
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
    DowntrendExitFamily, ExitFamilyContext, ManagedPosition, UptrendExitFamily,
)
from research.oanda_rule_based.backtest import (  # noqa: E402
    HistoricalSnapshots, Pending, Position, _h4_indices, _latest_closed, _pnl, _prepare_scope, _scope_name,
)
from research.oanda_profile5.timeframe_sweep import _frame, aggregate  # noqa: E402
from research.oanda_rule_based.review_threshold_variant import DATASETS, metrics  # noqa: E402

OUT = Path("artifacts/oanda_rule_based_exit_switch")
ROLL_BAND_R = 0.5


def simulate(dataset: str, roll_band: float, units: float = 1000.0, slippage_pips_per_side: float = 0.1) -> pd.DataFrame:
    cfg = DATASETS[dataset]
    instrument = cfg["instrument"]
    bid, ask = _frame(cfg["m5"] / "m5_bid.csv.gz"), _frame(cfg["m5"] / "m5_ask.csv.gz")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(cfg["m15"]); m30 = aggregate(m15, 30); h4 = _frame(cfg["h4"])
    entries = RuleBasedTrendEntries()
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    trade_cross = compared_cross = MacdCross.UNCERTAIN
    position: Position | None = None
    pending: Pending | None = None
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
    trade_seq = 0

    def close_position(timestamp, price, reason):
        nonlocal position
        assert position is not None
        net = _pnl(position, price, units)
        results.append({"trade_seq": trade_seq, "profile": position.profile, "side": position.side.value,
                        "entry_time": position.entry_time, "exit_time": timestamp, "entry_price": position.entry_price,
                        "exit_price": price, "net_usd": net, "net_r": net / position.initial_risk_usd,
                        "initial_risk_usd": position.initial_risk_usd,
                        "holding_hours": (timestamp - position.entry_time).total_seconds() / 3600.0, "exit_reason": reason})
        last_activity_h4[position.profile] = current_h4
        position = None

    def open_position(pos: Position):
        nonlocal position, trade_seq
        position = pos
        trade_seq += 1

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

        current_profit_r = float("nan")
        if position is not None:
            is_buy = position.side is OrderSide.BUY
            executable_close = float(bid_bar.close if is_buy else ask_bar.close)
            profit = _pnl(position, executable_close, units)
            current_profit_r = profit / position.initial_risk_usd
            bars_open = max(0, current_h4 - position.entry_h4_index)
            exit_context = ExitFamilyContext(snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"])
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
                    position.stop_loss = decision.stop_loss
                    position.take_profit = decision.take_profit
                    position.last_protection_reason = decision.reason

        quote = Quote(instrument, end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
        if position is not None or pending is not None:
            # roll check: only for a fresh same-profile MARKET signal while a same-profile position is near-flat
            if position is not None and abs(current_profit_r) <= roll_band:
                decision = entries.profile1(context, quote) if position.profile == 1 else entries.profile2(context, quote)
                if decision is not None and decision.profile == position.profile and last_activity_h4.get(position.profile) != current_h4:
                    is_buy = position.side is OrderSide.BUY
                    roll_price = (float(bid_bar.close) if is_buy else float(ask_bar.close))
                    close_position(timestamp, roll_price - slip if is_buy else roll_price + slip, "rolled")
                    last_activity_h4[decision.profile] = current_h4
                    if decision.order_type.value == "LIMIT":
                        pending = Pending(decision, timestamp, timestamp + pd.Timedelta(minutes=decision.expiration_minutes), current_h4)
                    else:
                        fill = (float(ask_bar.close) + slip) if decision.side is OrderSide.BUY else (float(bid_bar.close) - slip)
                        risk = abs(decision.stop_loss - fill) * units
                        open_position(Position(decision.profile, decision.side, timestamp, current_h4, fill, decision.stop_loss, decision.take_profit, risk))
            continue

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
        close_position(common[final_index], raw - slip if position.side is OrderSide.BUY else raw + slip, "end_of_test")
    return pd.DataFrame(results)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    dataset = sys.argv[1] if len(sys.argv) > 1 else "eurusd_2019_2026"
    band = float(sys.argv[2]) if len(sys.argv) > 2 else ROLL_BAND_R
    trades = simulate(dataset, band)
    trades.to_csv(OUT / f"roll_{dataset}_band{band}.csv.gz", index=False, compression="gzip")
    print(dataset, f"band={band}", metrics(trades))
    print("rolled trades:", (trades.exit_reason == "rolled").sum(), "of", len(trades))


if __name__ == "__main__":
    main()
