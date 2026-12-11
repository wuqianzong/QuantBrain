"""Second entry family: trade the H4 trend state without the M5/M15 timing clause.

The recall study showed 22% of +3R trends are captured within 48 hours, and
that ~80% of the misses are `no_signal`: the M5/M15 trigger never produced an
entry decision.  Only ~20% of misses are DI-blocked.  So the lever is the fast
timing clause, not the DI gate.

This tests the obvious second entry: when the H4 trend state flips, enter in
the new direction at the next M5 bar, with no M5/M15 trigger, and manage the
position with the production exit family (P1 exits for longs, P2 exits for
shorts).  High recall by construction; the exit engine has to carry the chop.

State definitions tested
    di          H4 +DI > -DI (up) / < (down)
    ema         H4 EMA50 > EMA200 (up) / < (down)
    close_ema   H4 close > EMA200 (up) / < (down)

Run:
    python3 -m research.oanda_rule_based.trend_recall_second_entry
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily,
    ExitFamilyContext,
    ManagedPosition,
    UptrendExitFamily,
)
from research.oanda_rule_based.backtest import _h4_indices, _h4_indices as _h4i, _pnl
from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, window_metrics

OUT = ROOT / "artifacts/oanda_rule_based/trend_recall"
PIP = 0.0001
SLIP = 0.1 * PIP


def h4_state_series(frame, kind: str) -> np.ndarray:
    """Per-M5-bar H4 state: +1 up, -1 down, 0 neutral."""
    values = frame.series["H4"].values
    if kind == "di":
        plus = np.asarray(values["adx_plus_di"], float)
        minus = np.asarray(values["adx_minus_di"], float)
        state_h4 = np.where(plus > minus, 1, np.where(plus < minus, -1, 0)).astype(np.int8)
    elif kind == "ema":
        fast = np.asarray(values["ema_50"], float)
        slow = np.asarray(values["ema_200"], float)
        state_h4 = np.where(fast > slow, 1, np.where(fast < slow, -1, 0)).astype(np.int8)
    elif kind == "close_ema":
        close = np.asarray(frame.h4.close, float)
        slow = np.asarray(values["ema_200"], float)
        state_h4 = np.where(close > slow, 1, np.where(close < slow, -1, 0)).astype(np.int8)
    else:
        raise ValueError(kind)
    idx = frame.bar_h4.astype(int)
    out = np.zeros(frame.n, dtype=np.int8)
    ok = idx >= 0
    out[ok] = state_h4[idx[ok]]
    return out


def simulate_state(
    frame,
    state: np.ndarray,
    *,
    units: float = 1000.0,
    stop_atr: float = 1.5,
    long_target: float = 0.05,
    short_target: float = 0.02,
) -> pd.DataFrame:
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    position = None
    results: list[dict] = []
    last_state = 0

    bo = frame.bid.open.to_numpy(float); bh = frame.bid.high.to_numpy(float)
    bl = frame.bid.low.to_numpy(float); bc = frame.bid.close.to_numpy(float)
    ao = frame.ask.open.to_numpy(float); ah = frame.ask.high.to_numpy(float)
    al = frame.ask.low.to_numpy(float); ac = frame.ask.close.to_numpy(float)
    h4_atr = np.asarray(frame.series["H4"].values["atr"], dtype=float)

    def close_pos(ts, price, reason, cur_h4):
        nonlocal position
        net = _pnl(position, price, units)
        results.append({
            "profile": position.profile, "side": position.side.value,
            "entry_time": position.entry_time, "exit_time": ts,
            "net_usd": net, "net_r": net / position.initial_risk_usd,
            "holding_hours": (ts - position.entry_time).total_seconds() / 3600.0,
            "exit_reason": reason, "entry_h4": position.entry_h4_index,
        })
        position = None

    for bi in range(frame.first, frame.n):
        if frame.bar_h4[bi] < 0:
            continue
        ts = frame.common[bi]
        cur_h4 = int(frame.bar_cur_h4[bi])
        s = int(state[bi])
        flipped = s != 0 and s != last_state

        if position is not None:
            if position.side is OrderSide.BUY:
                if bl[bi] <= position.stop_loss:
                    close_pos(ts, min(bo[bi], position.stop_loss) - SLIP, f"protective_stop:{position.last_protection_reason}", cur_h4)
                elif bh[bi] >= position.take_profit:
                    close_pos(ts, max(bo[bi], position.take_profit) - SLIP, "take_profit", cur_h4)
            else:
                if ah[bi] >= position.stop_loss:
                    close_pos(ts, max(ao[bi], position.stop_loss) + SLIP, f"protective_stop:{position.last_protection_reason}", cur_h4)
                elif al[bi] <= position.take_profit:
                    close_pos(ts, min(ao[bi], position.take_profit) + SLIP, "take_profit", cur_h4)

        if position is not None:
            sm5 = frame.series["M5"].snapshot(bi)
            sm15 = frame.series["M15"].snapshot(int(frame.bar_m15[bi]))
            sh4 = frame.series["H4"].snapshot(int(frame.bar_h4[bi]))
            sc = frame.series["M30"].snapshot(int(frame.bar_m30[bi])) if frame.bar_scope[bi] == "M30" else sh4
            ec = ExitFamilyContext(sm5, sm15, sc, sh4)
            is_buy = position.side is OrderSide.BUY
            exe_close = bc[bi] if is_buy else ac[bi]
            profit = _pnl(position, exe_close, units)
            managed = ManagedPosition("1", "EUR_USD", position.side, 73834 if position.profile == 1 else 63834,
                                      position.entry_price, bc[bi], profit, position.stop_loss, position.take_profit,
                                      max(0, cur_h4 - position.entry_h4_index))
            if position.profile == 1:
                dec = up_exit.evaluate(managed, ec)
            else:
                dec, position.track = down_exit.evaluate(managed, ec, position.track)
            if dec is not None:
                if dec.close_immediately:
                    close_pos(ts, exe_close - SLIP if is_buy else exe_close + SLIP, dec.reason, cur_h4)
                else:
                    position.stop_loss, position.take_profit, position.last_protection_reason = dec.stop_loss, dec.take_profit, dec.reason

        # Entry on a fresh H4 state flip, only when flat.
        if position is None and flipped:
            from research.oanda_rule_based.backtest import Position

            risk_price = stop_atr * float(h4_atr[int(frame.bar_h4[bi])])
            if s > 0:
                fill = ac[bi] + SLIP
                position = Position(1, OrderSide.BUY, ts, cur_h4, fill, fill - risk_price,
                                    fill + long_target, abs(risk_price) * units)
            else:
                fill = bc[bi] - SLIP
                position = Position(2, OrderSide.SELL, ts, cur_h4, fill, fill + risk_price,
                                    fill - short_target, abs(risk_price) * units)
            last_state = s

    if position is not None:
        fi = frame.n - 1
        raw = float(bc[fi] if position.side is OrderSide.BUY else ac[fi])
        close_pos(frame.common[fi], raw - SLIP if position.side is OrderSide.BUY else raw + SLIP,
                  "end_of_test", int(frame.bar_cur_h4[fi]))
    return pd.DataFrame(results)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    report = {}
    for kind in ("di", "ema", "close_ema"):
        state = h4_state_series(frame, kind)
        ledger = simulate_state(frame, state)
        ledger.to_csv(OUT / f"state_{kind}.csv.gz", index=False)
        report[kind] = window_metrics(ledger)
        print(f"\n=== H4 state entry: {kind} ({len(ledger)} trades) ===")
        for w, m in report[kind].items():
            print(f"  {w:10s} trades {m['trades']:4d} netR {m['net_r']:+.2f} PF {m['pf']:.3f} DD {m['max_dd_r']:.2f}R R/DD {m['net_r']/m['max_dd_r'] if m['max_dd_r'] else 0:.2f}")
    (OUT / "second_entry.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
