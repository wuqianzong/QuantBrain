"""Watchlist entries through the production exit engine.

Takes the entry bars produced by `blocked_confirmation_study` (immediate,
DI-flip confirmation, fixed delay) and replays them one position at a time with
the production exit family.  This answers whether the event-level improvement
in forward drift survives stop management and slot competition.

Run:
    python3 -m research.oanda_rule_based.blocked_watchlist_sim
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.strategies.rule_based_trend_exits import (
    DowntrendExitFamily, ExitFamilyContext, ManagedPosition, UptrendExitFamily,
)
from research.oanda_rule_based.backtest import Position, _pnl
from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, window_metrics

OUT = ROOT / "artifacts/oanda_rule_based/blocked_watchlist"
PIP = 0.0001
SLIP = 0.1 * PIP


def simulate_events(frame, entries: np.ndarray, profile: int) -> pd.DataFrame:
    up_exit, down_exit = UptrendExitFamily(), DowntrendExitFamily()
    position = None
    results = []
    bo = frame.bid.open.to_numpy(float); bh = frame.bid.high.to_numpy(float)
    bl = frame.bid.low.to_numpy(float); bc = frame.bid.close.to_numpy(float)
    ao = frame.ask.open.to_numpy(float); ah = frame.ask.high.to_numpy(float)
    al = frame.ask.low.to_numpy(float); ac = frame.ask.close.to_numpy(float)
    h4_atr = np.asarray(frame.series["H4"].values["atr"], dtype=float)

    def close_pos(ts, price, reason, cur_h4):
        nonlocal position
        net = _pnl(position, price, 1000.0)
        results.append({"profile": position.profile, "side": position.side.value, "entry_time": position.entry_time,
                        "exit_time": ts, "net_usd": net, "net_r": net / position.initial_risk_usd,
                        "holding_hours": (ts - position.entry_time).total_seconds() / 3600.0,
                        "exit_reason": reason})
        position = None

    for bi in range(frame.first, frame.n):
        if frame.bar_h4[bi] < 0:
            continue
        ts = frame.common[bi]; cur_h4 = int(frame.bar_cur_h4[bi])

        if position is not None:
            if position.side is OrderSide.BUY:
                if bl[bi] <= position.stop_loss:
                    close_pos(ts, min(bo[bi], position.stop_loss) - SLIP, "protective_stop", cur_h4)
                elif bh[bi] >= position.take_profit:
                    close_pos(ts, max(bo[bi], position.take_profit) - SLIP, "take_profit", cur_h4)
            else:
                if ah[bi] >= position.stop_loss:
                    close_pos(ts, max(ao[bi], position.stop_loss) + SLIP, "protective_stop", cur_h4)
                elif al[bi] <= position.take_profit:
                    close_pos(ts, min(ao[bi], position.take_profit) + SLIP, "take_profit", cur_h4)

        if position is not None:
            sm5 = frame.series["M5"].snapshot(bi)
            sm15 = frame.series["M15"].snapshot(int(frame.bar_m15[bi]))
            sh4 = frame.series["H4"].snapshot(int(frame.bar_h4[bi]))
            sc = frame.series["M30"].snapshot(int(frame.bar_m30[bi])) if frame.bar_scope[bi] == "M30" else sh4
            ec = ExitFamilyContext(sm5, sm15, sc, sh4)
            is_buy = position.side is OrderSide.BUY
            exe = bc[bi] if is_buy else ac[bi]
            managed = ManagedPosition("1", "EUR_USD", position.side, 73834 if position.profile == 1 else 63834,
                                      position.entry_price, bc[bi], _pnl(position, exe, 1000.0),
                                      position.stop_loss, position.take_profit,
                                      max(0, cur_h4 - position.entry_h4_index))
            if position.profile == 1:
                dec = up_exit.evaluate(managed, ec)
            else:
                dec, position.track = down_exit.evaluate(managed, ec, position.track)
            if dec is not None:
                if dec.close_immediately:
                    close_pos(ts, exe - SLIP if is_buy else exe + SLIP, dec.reason, cur_h4)
                else:
                    position.stop_loss, position.take_profit = dec.stop_loss, dec.take_profit

        if position is None and entries[bi] != 0:
            risk = max(1.5 * float(h4_atr[int(frame.bar_h4[bi])]), 0.003 if profile == 1 else 0.0)
            if profile == 1:
                fill = ac[bi] + SLIP
                position = Position(1, OrderSide.BUY, ts, cur_h4, fill, fill - risk, fill + 0.05, risk * 1000.0)
            else:
                fill = bc[bi] - SLIP
                position = Position(2, OrderSide.SELL, ts, cur_h4, fill, fill + risk, fill - 0.02, risk * 1000.0)
    if position is not None:
        fi = frame.n - 1
        raw = float(bc[fi] if position.side is OrderSide.BUY else ac[fi])
        close_pos(frame.common[fi], raw - SLIP if position.side is OrderSide.BUY else raw + SLIP, "end", int(frame.bar_cur_h4[fi]))
    return pd.DataFrame(results)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    d = pd.read_csv(OUT / "watchlist_detail.csv.gz")
    frame = prepare()
    report = {}
    for rule in ("immediate", "di_flip", "delay_12"):
        for cohort, profile in (("P1 blocked", 1), ("P2 blocked", 2)):
            sub = d[(d.cohort == cohort) & (d.rule == rule)]
            entries = np.zeros(frame.n, dtype=np.int8)
            for bar in sub.entry_bar.unique():
                if 0 <= bar < frame.n:
                    entries[int(bar)] = 1 if profile == 1 else -1
            led = simulate_events(frame, entries, profile)
            report[f"{cohort}|{rule}"] = window_metrics(led)
            led.to_csv(OUT / f"trades_{cohort.split()[0]}_{rule}.csv.gz", index=False)
            print(f"\n=== {cohort} / {rule} ({len(led)} trades) ===")
            for w, m in report[f"{cohort}|{rule}"].items():
                rd = m["net_r"] / m["max_dd_r"] if m["max_dd_r"] else 0.0
                print(f"  {w:10s} trades {m['trades']:4d} netR {m['net_r']:+.2f} PF {m['pf']:.3f} DD {m['max_dd_r']:.2f}R R/DD {rd:.2f}")
    (OUT / "watchlist_sim.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
