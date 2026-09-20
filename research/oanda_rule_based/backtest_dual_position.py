"""P1/P2 replay variant: at most one uptrend (Profile 1, long) and one
downtrend (Profile 2, short) position concurrently, instead of the baseline's
single global one-position-at-a-time constraint.

Profile 1 only ever holds BUY positions and Profile 2 only ever holds SELL
positions, so this is a true simultaneous long+short hold on OANDA and
requires a hedging-enabled account to run live; the baseline serializes them
because the existing account is configured as OANDA's default non-hedging
(netting) mode. This module is research-only: it reuses the unmodified entry
rules and exit families from backtest.py and only changes how many
concurrent slots the portfolio may occupy.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from quantbrain.domain import OrderSide, Quote
from quantbrain.strategies.rule_based_trend import (
    MacdCross, RuleBasedTrendContext, RuleBasedTrendEntries, current_macd_cross, infer_recent_trend,
)
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily, ExitFamilyContext, ManagedPosition, UptrendExitFamily,
)
from research.oanda_rule_based.backtest import (
    H4_BID, M5_ASK, M5_BID, M15_BID, MT5_TRADES,
    HistoricalSnapshots, Pending, Position,
    _h4_indices, _latest_closed, _metrics, _pnl, _prepare_scope, _scope_name,
    metatrader_benchmark,
)
from research.oanda_profile5.pipeline import sha256
from research.oanda_profile5.timeframe_sweep import _frame, aggregate

ROOT = Path("artifacts/oanda_rule_based")
REPORT = ROOT / "reports" / "backtest_dual_position.json"
TRADES = ROOT / "trades" / "backtest_dual_position.csv.gz"


def simulate(
    start: str,
    end: str,
    units: float = 1000.0,
    slippage_pips_per_side: float = 0.1,
    use_dynamic_exits: bool = True,
) -> pd.DataFrame:
    bid = _frame(M5_BID)
    ask = _frame(M5_ASK)
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    m15 = _frame(M15_BID)
    m30 = aggregate(m15, 30)
    h4 = _frame(H4_BID)
    entries = RuleBasedTrendEntries()
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    trade_cross = compared_cross = MacdCross.UNCERTAIN
    positions: dict[int, Position | None] = {1: None, 2: None}
    pending: Pending | None = None  # only Profile 2 ever issues a GTD limit order
    last_activity_h4: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    slip = slippage_pips_per_side * 0.0001
    start_ts, end_ts = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    warmup_start = start_ts - pd.Timedelta(days=400)
    bid = bid[(bid.index >= warmup_start) & (bid.index < end_ts)]
    ask = ask[(ask.index >= warmup_start) & (ask.index < end_ts)]
    m15, m30, h4 = (
        frame[(frame.index >= warmup_start) & (frame.index < end_ts)]
        for frame in (m15, m30, h4)
    )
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

    def close_position(profile: int, timestamp: pd.Timestamp, price: float, reason: str) -> None:
        position = positions[profile]
        assert position is not None
        net = _pnl(position, price, units)
        results.append({
            "profile": position.profile, "side": position.side.value,
            "entry_time": position.entry_time, "exit_time": timestamp,
            "entry_price": position.entry_price, "exit_price": price,
            "net_usd": net, "net_r": net / position.initial_risk_usd,
            "holding_hours": (timestamp - position.entry_time).total_seconds() / 3600.0,
            "exit_reason": reason,
        })
        last_activity_h4[profile] = current_h4
        positions[profile] = None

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
        if (base_index - first) % 50000 == 0:
            print(f"replay {timestamp.isoformat()} ({base_index - first:,} bars)", flush=True)
        scope_name = _scope_name(series["M30"], m30_index)
        snapshots = {
            "M5": series["M5"].snapshot(base_index),
            "M15": series["M15"].snapshot(m15_index),
            "H4": series["H4"].snapshot(h4_index),
        }
        if scope_name == "M30":
            snapshots["M30"] = series["M30"].snapshot(m30_index)
        trade_cross = current_macd_cross(snapshots["M5"], trade_cross)
        compared_cross = current_macd_cross(snapshots["M15"], compared_cross)
        context = RuleBasedTrendContext(
            snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"],
            infer_recent_trend(snapshots["M5"]), trade_cross, compared_cross,
        )
        exit_context = ExitFamilyContext(
            snapshots["M5"], snapshots["M15"], snapshots[scope_name], snapshots["H4"]
        )
        bid_bar, ask_bar = bid.iloc[base_index], ask.iloc[base_index]

        if pending is not None:
            if timestamp >= pending.expiry_time:
                pending = None
            elif positions[2] is not None:
                pass  # Profile 2 slot already occupied; leave the limit order resting
            elif float(ask_bar.high) >= pending.decision.entry_price:
                fill = max(float(ask_bar.open), pending.decision.entry_price) - slip
                risk = abs(pending.decision.stop_loss - fill) * units
                positions[2] = Position(2, OrderSide.SELL, timestamp, current_h4, fill,
                                         pending.decision.stop_loss, pending.decision.take_profit, risk)
                pending = None

        for profile in (1, 2):
            position = positions[profile]
            if position is None:
                continue
            if position.side is OrderSide.BUY:
                if float(bid_bar.low) <= position.stop_loss:
                    close_position(profile, timestamp, min(float(bid_bar.open), position.stop_loss) - slip, f"protective_stop:{position.last_protection_reason}")
                elif float(bid_bar.high) >= position.take_profit:
                    close_position(profile, timestamp, max(float(bid_bar.open), position.take_profit) - slip, "take_profit")
            else:
                if float(ask_bar.high) >= position.stop_loss:
                    close_position(profile, timestamp, max(float(ask_bar.open), position.stop_loss) + slip, f"protective_stop:{position.last_protection_reason}")
                elif float(ask_bar.low) <= position.take_profit:
                    close_position(profile, timestamp, min(float(ask_bar.open), position.take_profit) + slip, "take_profit")

            position = positions[profile]
            if position is not None and use_dynamic_exits:
                executable_close = float(bid_bar.close if position.side is OrderSide.BUY else ask_bar.close)
                profit = _pnl(position, executable_close, units)
                managed = ManagedPosition(
                    str(len(results) + 1), "EUR_USD", position.side,
                    73834 if profile == 1 else 63834,
                    position.entry_price, float(bid_bar.close), profit,
                    position.stop_loss, position.take_profit,
                    max(0, current_h4 - position.entry_h4_index),
                )
                if profile == 1:
                    decision = up_exit.evaluate(managed, exit_context)
                else:
                    decision, position.track = down_exit.evaluate(managed, exit_context, position.track)
                if decision is not None:
                    if decision.close_immediately:
                        exit_price = executable_close - slip if position.side is OrderSide.BUY else executable_close + slip
                        close_position(profile, timestamp, exit_price, decision.reason)
                    else:
                        position.stop_loss = decision.stop_loss
                        position.take_profit = decision.take_profit
                        position.last_protection_reason = decision.reason

        quote = Quote("EUR_USD", end_of_bar.isoformat(), float(bid_bar.close), float(ask_bar.close))
        for evaluator in (entries.profile1, entries.profile2):
            decision = evaluator(context, quote)
            if decision is None or last_activity_h4.get(decision.profile) == current_h4:
                continue
            if positions[decision.profile] is not None:
                continue
            if decision.profile == 2 and pending is not None:
                continue
            last_activity_h4[decision.profile] = current_h4
            if decision.order_type.value == "LIMIT":
                pending = Pending(decision, timestamp, timestamp + pd.Timedelta(minutes=decision.expiration_minutes), current_h4)
            else:
                fill = (float(ask_bar.close) + slip) if decision.side is OrderSide.BUY else (float(bid_bar.close) - slip)
                risk = abs(decision.stop_loss - fill) * units
                positions[decision.profile] = Position(decision.profile, decision.side, timestamp, current_h4, fill,
                                                         decision.stop_loss, decision.take_profit, risk)

    final_index = min(len(common) - 1, int(common.searchsorted(end_ts, side="left") - 1))
    for profile in (1, 2):
        if positions[profile] is not None:
            position = positions[profile]
            final_bar = bid.iloc[final_index] if position.side is OrderSide.BUY else ask.iloc[final_index]
            raw = float(final_bar.close)
            current_h4, _ = _h4_indices(h4.index, common[final_index] + pd.Timedelta(minutes=5))
            close_position(profile, common[final_index], raw - slip if position.side is OrderSide.BUY else raw + slip, "end_of_test")
    return pd.DataFrame(results).sort_values("entry_time").reset_index(drop=True) if results else pd.DataFrame(results)


def run_report(start: str, end: str) -> dict[str, Any]:
    trades = simulate(start, end)
    TRADES.parent.mkdir(parents=True, exist_ok=True)
    trades.to_csv(TRADES, index=False, compression="gzip")
    yearly = {}
    if not trades.empty:
        years = pd.to_datetime(trades.entry_time, utc=True).dt.year
        for year in sorted(years.unique()):
            yearly[str(year)] = _metrics(trades[years == year])
    report = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "strategy": "legacy Profile 1/2 plus shared 73834/63834 exits (dual-position variant)",
        "broker": "OANDA",
        "instrument": "EUR_USD",
        "period": {"start": start, "end_exclusive": end},
        "data": {
            "m5_bid_sha256": sha256(M5_BID),
            "m5_ask_sha256": sha256(M5_ASK),
            "m15_bid_sha256": sha256(M15_BID),
            "h4_bid_sha256": sha256(H4_BID),
        },
        "assumptions": {
            "decision_clock": "completed M5 bar",
            "higher_timeframes": "latest completed M15/M30/native-OANDA-H4 bar",
            "execution": "OANDA bid/ask OHLC; stop-first if both barriers occur in one M5 bar",
            "units": 1000,
            "slippage_pips_per_side": 0.1,
            "financing": "not included",
            "portfolio": "at most one Profile 1 (long) and one Profile 2 (short) position concurrently; "
                         "requires a hedging-enabled OANDA account to trade live, unlike the netted baseline",
        },
        "combined": _metrics(trades),
        "profile_1": _metrics(trades[trades.profile == 1]) if not trades.empty else _metrics(trades),
        "profile_2": _metrics(trades[trades.profile == 2]) if not trades.empty else _metrics(trades),
        "yearly": yearly,
        "metatrader_reference": metatrader_benchmark(),
        "verdict_scope": "economic verification, not tick/event parity",
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2020-01-01")
    parser.add_argument("--end", default="2026-09-04")
    args = parser.parse_args()
    print(json.dumps(run_report(args.start, args.end), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
