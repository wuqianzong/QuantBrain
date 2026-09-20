"""Exit-policy panel (run after h3_context_gate_panel). Build (1) intra-signal-bar M15 entry features and (2) rung-by-rung path
records for every candidate, simulated WITHOUT any RSI exit (stop only), so any
rung-exit policy (the frozen RSI rule, a learned policy, an oracle) can be
replayed on identical records."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_profile5.h3_context_gate_panel import (INSTRUMENTS, OUT, ROOT, STEP_ATR, REF_LEVEL, ALPHA, RSI_WINDOW, _frame, rsi,
                         reject_rsi_strength)
from research.oanda_profile5.h3_rsi_exit import hac_mean_standard_error, HAC_LAGS  # noqa: E402

S = OUT.parent
MAX_RUNGS = 40


def rsi_stats(w, is_buy):
    dw = w if is_buy else 100.0 - w
    rejected, mean, ub = reject_rsi_strength(dw, REF_LEVEL, ALPHA, "student_t")
    se = hac_mean_standard_error(dw, HAC_LAGS)
    slope = float(dw[-10:].mean() - dw[-20:-10].mean())
    return rejected, mean, ub, se, float(dw[-1]), slope, float(dw.std(ddof=1))


def run(name):
    src, pip, era = INSTRUMENTS[name]
    m15_bid, m15_ask = _frame(ROOT / src / "raw" / "m15_bid.csv.gz"), _frame(ROOT / src / "raw" / "m15_ask.csv.gz")
    idx = m15_bid.index.intersection(m15_ask.index)
    m15_bid, m15_ask = m15_bid.loc[idx], m15_ask.loc[idx]
    bl, bh, bc, bv = (m15_bid[k].to_numpy(float) for k in ("low", "high", "close", "volume"))
    al, ah, acl = (m15_ask[k].to_numpy(float) for k in ("low", "high", "close"))
    rsi_arr = np.array([np.nan if x is None else x for x in rsi(bc.tolist(), 14)], dtype=float)
    pos = {t: i for i, t in enumerate(idx)}
    panel = pd.read_csv(S / "panel" / f"panel_{name}.csv.gz", parse_dates=["signal_time", "decision_time"])
    h3 = pd.read_csv(S / "panel" / f"h3_bid_{name}.csv.gz", index_col=0, parse_dates=True)
    upper = (h3.close.rolling(20).mean() + 2 * h3.close.rolling(20).std(ddof=0))
    lower = (h3.close.rolling(20).mean() - 2 * h3.close.rolling(20).std(ddof=0))
    entry_rows, rung_rows = [], []
    for t in panel.itertuples(index=False):
        is_buy = t.side == "BUY"
        d = 1.0 if is_buy else -1.0
        atr_v = t.barrier_atr_h3
        s0 = pos.get(t.signal_time)
        start = pos[t.decision_time]
        # ---- intra-signal-bar features
        band = upper.loc[t.signal_time] if is_buy else lower.loc[t.signal_time]
        seg = bc[s0:start] if s0 is not None else np.array([])
        beyond = (d * (seg - band) > 0) if len(seg) else np.array([False])
        first = int(np.argmax(beyond)) if beyond.any() else 12
        if beyond.any():
            after = d * (seg[first:] - band) / atr_v
            run_max = np.maximum.accumulate(after)
            pullback = float((run_max - after).max())
        else:
            pullback = np.nan
        vol_seg = bv[s0:start] if s0 is not None else np.array([1.0])
        wnd = rsi_arr[start - RSI_WINDOW:start]
        e_rej, e_mean, e_ub, e_se, e_last, e_slope, e_sd = (np.nan,) * 7
        if len(wnd) == RSI_WINDOW and not np.isnan(wnd).any():
            e_rej, e_mean, e_ub, e_se, e_last, e_slope, e_sd = rsi_stats(wnd, is_buy)
        entry_rows.append({
            "panel_name": name, "signal_time": t.signal_time,
            "m15_first_cross_idx": first, "m15_frac_beyond": float(beyond.mean()) if len(seg) else np.nan,
            "m15_intrabar_pullback_atr": pullback,
            "m15_last4_vol_share": float(vol_seg[-4:].sum() / max(vol_seg.sum(), 1e-12)),
            "m15_path_atr": float(np.abs(np.diff(seg)).sum() / atr_v) if len(seg) > 1 else np.nan,
            "entry_rsi_mean": e_mean, "entry_rsi_ub": e_ub, "entry_rsi_rejected": float(e_rej) if e_rej == e_rej else np.nan,
            "entry_rsi_last": e_last, "entry_rsi_slope": e_slope, "entry_rsi_sd": e_sd,
            "month": t.signal_time.month, "dom": t.signal_time.day,
        })
        # ---- rung path until stop, no RSI exits
        next_cp, mfe, mae, last_rung_off, n = 1, 0.0, 0.0, 0, len(bc)
        path_abs = 0.0
        beyond_cnt = 0
        prev_xc = t.entry_price
        recs = []
        stopped_off = None
        for off in range(n - start):
            i = start + off
            if is_buy:
                stop_hit, xc = bl[i] <= t.stop_loss, bc[i]
            else:
                stop_hit, xc = ah[i] >= t.stop_loss, acl[i]
            if stop_hit:
                stopped_off = off + 1
                break
            prog = d * (xc - t.entry_price) / atr_v
            path_abs += abs(xc - prev_xc) / atr_v
            prev_xc = xc
            beyond_cnt += int(prog > 0)
            mfe, mae = max(mfe, prog), min(mae, prog)
            reached = math.floor((prog + 1e-12) / STEP_ATR)
            if reached >= next_cp:
                next_cp = reached + 1
                end = i + 1
                w = rsi_arr[end - RSI_WINDOW:end]
                if len(w) == RSI_WINDOW and not np.isnan(w).any():
                    rej, rmean, rub, rse, rlast, rslope, rsd = rsi_stats(w, is_buy)
                else:
                    rej, rmean, rub, rse, rlast, rslope, rsd = (np.nan,) * 7
                recs.append({
                    "panel_name": name, "instrument": t.instrument, "era": era, "year": t.year,
                    "signal_time": t.signal_time, "side": t.side, "barrier_atr_h3": atr_v,
                    "rung": reached, "progress": prog, "bars": off + 1, "mfe": mfe, "mae": mae,
                    "velocity": prog / (off + 1), "bars_since_prev_rung": off + 1 - last_rung_off,
                    "pullback_from_mfe": mfe - prog, "path_roughness": path_abs / (off + 1),
                    "frac_beyond_entry": beyond_cnt / (off + 1),
                    "rsi_rejected": float(rej) if rej == rej else np.nan, "rsi_mean": rmean, "rsi_ub": rub,
                    "rsi_se": rse, "rsi_last": rlast, "rsi_slope": rslope, "rsi_sd": rsd,
                    "hour": idx[i].hour, "dow": idx[i].dayofweek,
                    "spread_now_atr": (acl[i] - bc[i]) / atr_v,
                    "dist_to_stop": prog + 1.5,
                })
                last_rung_off = off + 1
                if len(recs) >= MAX_RUNGS:
                    pass
        max_rung = max([r["rung"] for r in recs], default=0)
        for r in recs:
            r["max_rung_final"] = max_rung
            r["next_rung_reached"] = int(max_rung > r["rung"])
            r["runway"] = (max_rung - r["rung"]) * STEP_ATR
            r["stopped"] = int(stopped_off is not None)
        rung_rows.extend(recs)
    pd.DataFrame(entry_rows).to_csv(S / "panel" / f"entry_m15_{name}.csv.gz", index=False, compression="gzip")
    rd = pd.DataFrame(rung_rows)
    rd.to_csv(S / "panel" / f"rungs_{name}.csv.gz", index=False, compression="gzip")
    print(name, "entries", len(entry_rows), "rung records", len(rd), "trades with >=1 rung", rd.signal_time.nunique(), flush=True)


if __name__ == "__main__":
    for nm in (sys.argv[1:] or list(INSTRUMENTS)):
        run(nm)
