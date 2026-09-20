"""Confirmation-entry variant (run after h3_context_gate_panel). Predeclared structural variant: defer entry until the first +K ATR executable
close from the original H3 entry price and the RSI test at that rung is NOT
rejected; keep the original stop; continue the frozen runner on the original
rung grid.  Also compute the perfect-rung-exit oracle bound for the base rule."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_profile5.h3_context_gate_panel import (INSTRUMENTS, OUT, ROOT, HORIZON_M15, STEP_ATR, REF_LEVEL, ALPHA, RSI_WINDOW, SLIPPAGE_PIPS,
                         ADVERSE_RATE, _frame, aggregate, rsi, reject_rsi_strength, financing_days_held,
                         select_with_concurrency_cap)

S = OUT.parent
CONFIRM_RUNGS = (1, 2)  # +0.5 and +1.0 ATR


def simulate_confirm(side, entry, stop, atr_v, start, bl, bh, bc, al, ah, acl, rsi_arr, confirm_rung):
    is_buy = side == "BUY"
    d = 1.0 if is_buy else -1.0
    n = len(bc)
    next_cp = 1
    entered = False
    fill = None
    fill_off = None
    last_close = entry
    for off in range(n - start):
        i = start + off
        if is_buy:
            stop_hit, xc = bl[i] <= stop, bc[i]
        else:
            stop_hit, xc = ah[i] >= stop, acl[i]
        if stop_hit:
            if entered:
                return d * (stop - fill) / atr_v, "STOP", off + 1, fill, fill_off
            return None, "NEVER_CONFIRMED", off + 1, None, None
        last_close = xc
        prog = d * (xc - entry) / atr_v
        reached = math.floor((prog + 1e-12) / STEP_ATR)
        if reached >= next_cp:
            next_cp = reached + 1
            end = i + 1
            rejected = True
            if end - RSI_WINDOW >= 0:
                w = rsi_arr[end - RSI_WINDOW:end]
                if not np.isnan(w).any():
                    dw = w if is_buy else 100.0 - w
                    rejected, _, _ = reject_rsi_strength(dw, REF_LEVEL, ALPHA, "student_t")
            if not entered:
                if reached >= confirm_rung and not rejected:
                    # enter at next M15 open (executable side)
                    if i + 1 >= n:
                        return None, "NEVER_CONFIRMED", off + 1, None, None
                    fill = ask_open[i + 1] if is_buy else bid_open[i + 1]
                    fill_off = off + 1
                    entered = True
                elif reached >= confirm_rung and rejected:
                    return None, "REJECTED_AT_CONFIRM", off + 1, None, None
            else:
                if rejected:
                    return d * (xc - fill) / atr_v, "RSI_EXIT", off + 1, fill, fill_off
    if entered:
        return d * (last_close - fill) / atr_v, "CENSORED", n - start, fill, fill_off
    return None, "NEVER_CONFIRMED", n - start, None, None


def run(name):
    global ask_open, bid_open
    src, pip, era = INSTRUMENTS[name]
    m15_bid, m15_ask = _frame(ROOT / src / "raw" / "m15_bid.csv.gz"), _frame(ROOT / src / "raw" / "m15_ask.csv.gz")
    idx = m15_bid.index.intersection(m15_ask.index)
    m15_bid, m15_ask = m15_bid.loc[idx], m15_ask.loc[idx]
    bl, bh, bc, bid_open = (m15_bid[k].to_numpy(float) for k in ("low", "high", "close", "open"))
    al, ah, acl, ask_open = (m15_ask[k].to_numpy(float) for k in ("low", "high", "close", "open"))
    rsi_arr = np.array([np.nan if x is None else x for x in rsi(bc.tolist(), 14)], dtype=float)
    m15_pos = {t: i for i, t in enumerate(idx)}
    panel = pd.read_csv(S / "panel" / f"panel_{name}.csv.gz", parse_dates=["signal_time", "decision_time"])
    out = []
    for r in panel.itertuples(index=False):
        start = m15_pos[r.decision_time]
        row = {"instrument": r.instrument, "era": era, "year": r.year, "decision_time": r.decision_time,
               "side": r.side, "barrier_atr_h3": r.barrier_atr_h3, "entry_price": r.entry_price,
               "base_pnl_cost": r.pnl_cost_atr, "mfe_atr": r.mfe_atr}
        for k in CONFIRM_RUNGS:
            pnl, et, bars, fill, foff = simulate_confirm(r.side, r.entry_price, r.stop_loss, r.barrier_atr_h3, start,
                                                         bl, bh, bc, al, ah, acl, rsi_arr, k)
            row[f"c{k}_pnl"], row[f"c{k}_type"], row[f"c{k}_bars"], row[f"c{k}_fill_off"] = pnl, et, bars, foff
            if pnl is not None:
                entry_t = idx[start + foff]
                rel = idx[start + bars - 1] + pd.Timedelta(minutes=15)
                fd = financing_days_held(entry_t, rel) if rel > entry_t else 0
                row[f"c{k}_pnl_cost"] = pnl - 2 * SLIPPAGE_PIPS * pip / r.barrier_atr_h3 + fd * ADVERSE_RATE * fill / (365 * r.barrier_atr_h3)
                row[f"c{k}_release"] = rel
            else:
                row[f"c{k}_pnl_cost"] = np.nan
                row[f"c{k}_release"] = pd.NaT
        out.append(row)
    df = pd.DataFrame(out)
    df.to_csv(S / "panel" / f"confirm_{name}.csv.gz", index=False, compression="gzip")
    return df


def met(p):
    p = np.asarray(p, float)
    p = p[~np.isnan(p)]
    if len(p) == 0:
        return "n=0"
    pos, neg = p[p > 0].sum(), -p[p < 0].sum()
    return f"PF={pos/neg if neg else 99:.3f} mean={p.mean():+.3f} n={len(p)}"


if __name__ == "__main__":
    frames = [run(nm) for nm in INSTRUMENTS]
    df = pd.concat(frames, ignore_index=True)
    modern, pre = df[df.era == "modern"], df[df.era == "pre2015"]
    # oracle exit bound on base rule: exit at best rung reached (>=0.5) else stop
    for nm, f in (("modern", modern), ("pre2015", pre)):
        oracle = np.where(f.mfe_atr >= 0.5, np.floor(f.mfe_atr / 0.5) * 0.5, -1.5)
        print(f"ORACLE rung exit {nm}: {met(oracle)} | base costed: {met(f.base_pnl_cost)}")
    for k in CONFIRM_RUNGS:
        print(f"\n== confirm at +{k*0.5} ATR ==")
        for nm, f in (("modern", modern), ("dev15-20", modern[modern.year <= 2020]), ("recent21-26", modern[modern.year >= 2021]), ("pre2015", pre)):
            print(f"  {nm}: {met(f[f'c{k}_pnl_cost'])}  types={f[f'c{k}_type'].value_counts().to_dict()}")
        print("  by instrument:", {i: met(g[f"c{k}_pnl_cost"]) for i, g in df.groupby("instrument")})
        print("  by year:", {int(y): met(g[f"c{k}_pnl_cost"]).split()[0] for y, g in df.groupby("year")})
