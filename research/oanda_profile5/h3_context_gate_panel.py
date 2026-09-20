"""Context-gate panel: rebuild H3 Profile 5 candidates for every available OANDA instrument with
context features and the frozen uncapped RSI-runner outcome.

Run: python -m research.oanda_profile5.h3_context_gate_panel [INSTRUMENT ...]

Parity target: quantbrain mt5-standard-v1 indicators, research.oanda_profile5
h3_pipeline candidate rule and h3_rsi_unlimited_horizon runner simulation.
"""
from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "oanda_profile5_h3_context_gate" / "panel"
OUT.mkdir(parents=True, exist_ok=True)

from quantbrain.market.indicators import rsi  # noqa: E402
from research.oanda_profile5.h3_financing_calibration import financing_days_held  # noqa: E402
from research.oanda_profile5.h3_portfolio_cost_validation import select_with_concurrency_cap  # noqa: E402
from research.oanda_profile5.h3_rsi_exit import reject_rsi_strength  # noqa: E402
from research.oanda_profile5.timeframe_sweep import _frame, aggregate  # noqa: E402

INSTRUMENTS = {
    # name: (source dir, pip size, era)
    "EUR_USD": ("artifacts/oanda_profile5", 0.0001, "modern"),
    "USD_JPY": ("artifacts/oanda_profile5_usdjpy", 0.01, "modern"),
    "GBP_USD": ("artifacts/oanda_profile5_gbpusd", 0.0001, "modern"),
    "AUD_USD": ("artifacts/oanda_profile5_audusd", 0.0001, "modern"),
    "NZD_USD": ("artifacts/oanda_profile5_nzdusd", 0.0001, "modern"),
    "USD_CAD": ("artifacts/oanda_profile5_usdcad", 0.0001, "modern"),
    "USD_CHF": ("artifacts/oanda_profile5_usdchf", 0.0001, "modern"),
    "EUR_USD_PRE": ("artifacts/oanda_profile5_pre2015_eurusd", 0.0001, "pre2015"),
    "USD_JPY_PRE": ("artifacts/oanda_profile5_pre2015_usdjpy", 0.01, "pre2015"),
}
H3_MIN = 180
HORIZON_M15 = 48 * 12
STOP_MULT, TARGET_MULT = 1.5, 2.0
STEP_ATR, REF_LEVEL, ALPHA = 0.5, 60.0, 0.05
RSI_WINDOW = 30
SLIPPAGE_PIPS = 0.10
ADVERSE_RATE = -0.02


def mt5_atr(high, low, close, period=14):
    prev_close = np.roll(close, 1)
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev_close), np.abs(low - prev_close)))
    tr[0] = np.nan
    return pd.Series(tr).rolling(period).mean().to_numpy(), tr


def bollinger(close, period=20, dev=2.0):
    s = pd.Series(close)
    mid = s.rolling(period).mean()
    sd = s.rolling(period).std(ddof=0)
    return (mid + dev * sd).to_numpy(), mid.to_numpy(), (mid - dev * sd).to_numpy()


def simulate(side, entry, stop, atr_v, start, bid_low, bid_high, bid_close, ask_low, ask_high, ask_close, rsi_arr):
    is_buy = side == "BUY"
    d = 1.0 if is_buy else -1.0
    next_cp = 1
    n = len(bid_close)
    last_close = entry
    max_prog, min_prog = 0.0, 0.0
    for off in range(n - start):
        i = start + off
        if is_buy:
            stop_hit = bid_low[i] <= stop
            xc = bid_close[i]
        else:
            stop_hit = ask_high[i] >= stop
            xc = ask_close[i]
        if stop_hit:
            return -1.5, "STOP", off + 1, None, max_prog, min_prog
        last_close = xc
        prog = d * (xc - entry) / atr_v
        max_prog = max(max_prog, prog)
        min_prog = min(min_prog, prog)
        reached = math.floor((prog + 1e-12) / STEP_ATR)
        if reached >= next_cp:
            next_cp = reached + 1
            end = i + 1
            if end - RSI_WINDOW >= 0:
                w = rsi_arr[end - RSI_WINDOW:end]
                if not np.isnan(w).any():
                    dw = w if is_buy else 100.0 - w
                    rejected, _, _ = reject_rsi_strength(dw, REF_LEVEL, ALPHA, "student_t")
                    if rejected:
                        return prog, "RSI_EXIT", off + 1, reached * STEP_ATR, max_prog, min_prog
    prog = d * (last_close - entry) / atr_v
    return prog, "CENSORED", n - start, None, max_prog, min_prog


def build(name: str) -> pd.DataFrame:
    src, pip, era = INSTRUMENTS[name]
    t0 = time.time()
    m15_bid, m15_ask = _frame(ROOT / src / "raw" / "m15_bid.csv.gz"), _frame(ROOT / src / "raw" / "m15_ask.csv.gz")
    idx = m15_bid.index.intersection(m15_ask.index)
    m15_bid, m15_ask = m15_bid.loc[idx], m15_ask.loc[idx]
    h3_bid, h3_ask = aggregate(m15_bid, H3_MIN), aggregate(m15_ask, H3_MIN)
    h3i = h3_bid.index.intersection(h3_ask.index)
    h3_bid, h3_ask = h3_bid.loc[h3i], h3_ask.loc[h3i]
    h3_bid.to_csv(OUT / f"h3_bid_{name}.csv.gz", compression="gzip")

    o, h, l, c, v = (h3_bid[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    ao, ac = h3_ask.open.to_numpy(float), h3_ask.close.to_numpy(float)
    a, tr = mt5_atr(h, l, c)
    up, mid, lo = bollinger(c)
    bw = up - lo
    n = len(c)
    outside = (c > up) | (c < lo)
    fresh_buy = (o < up) & (c > up)
    fresh_sell = (o > lo) & (c < lo)
    times = h3_bid.index
    m15_pos = {t: i for i, t in enumerate(idx)}
    bl, bh, bc = m15_bid.low.to_numpy(float), m15_bid.high.to_numpy(float), m15_bid.close.to_numpy(float)
    al, ah, acl = m15_ask.low.to_numpy(float), m15_ask.high.to_numpy(float), m15_ask.close.to_numpy(float)
    rsi_arr = np.array([np.nan if x is None else x for x in rsi(bc.tolist(), 14)], dtype=float)
    absdiff = np.abs(np.diff(c, prepend=np.nan))

    rows = []
    for i in range(100, n - 1):
        if np.isnan(a[i]) or np.isnan(up[i]):
            continue
        if fresh_buy[i]:
            side, d = "BUY", 1.0
        elif fresh_sell[i]:
            side, d = "SELL", -1.0
        else:
            continue
        dt = times[i + 1]
        start = m15_pos.get(dt)
        if start is None or start + HORIZON_M15 > len(idx):
            continue
        entry = ao[i + 1] if side == "BUY" else o[i + 1]
        atr_v = a[i]
        band = up[i] if side == "BUY" else lo[i]
        rng = max(h[i] - l[i], 1e-12)
        stop = entry - d * STOP_MULT * atr_v
        recent_atr = a[max(0, i - 99): i + 1]
        recent_atr = recent_atr[~np.isnan(recent_atr)]
        path10 = absdiff[i - 9: i + 1].sum()

        def ret(k):
            return d * (c[i] - c[i - k]) / atr_v if i - k >= 0 else np.nan

        def sma_dist(k):
            return d * (c[i] - c[i - k + 1: i + 1].mean()) / atr_v if i - k + 1 >= 0 else np.nan

        def pct(arr, k):
            w = arr[max(0, i - k + 1): i + 1]
            w = w[~np.isnan(w)]
            return float((w <= arr[i]).mean()) if len(w) >= k // 2 else np.nan

        def eff(k):
            if i - k < 0:
                return np.nan
            p = absdiff[i - k + 1: i + 1].sum()
            return abs(c[i] - c[i - k]) / max(p, 1e-12)

        def range_pos(k):
            if i - k + 1 < 0:
                return np.nan
            lo_k, hi_k = l[i - k + 1: i + 1].min(), h[i - k + 1: i + 1].max()
            pos = (c[i] - lo_k) / max(hi_k - lo_k, 1e-12)
            return pos if side == "BUY" else 1.0 - pos

        j, since = i - 1, 0
        while j >= 0 and since < 200 and not outside[j]:
            j -= 1
            since += 1
        same = fresh_buy if side == "BUY" else fresh_sell
        opp = fresh_sell if side == "BUY" else fresh_buy
        lo80 = max(0, i - 80)
        tr40 = tr[max(1, i - 39): i + 1]
        tr480 = tr[max(1, i - 479): i + 1]

        pnl, etype, ebars, cp, mfe, mae = simulate(side, entry, stop, atr_v, start, bl, bh, bc, al, ah, acl, rsi_arr)
        rows.append({
            "instrument": name.replace("_PRE", ""), "era": era, "signal_time": times[i], "decision_time": dt,
            "side": side, "entry_price": entry, "barrier_atr_h3": atr_v, "stop_loss": stop,
            # original 14 diagnostics
            "breakout_atr": d * (c[i] - band) / atr_v,
            "body_atr": abs(c[i] - o[i]) / atr_v,
            "range_atr": rng / atr_v,
            "directional_close_location": (c[i] - l[i]) / rng if side == "BUY" else (h[i] - c[i]) / rng,
            "entry_gap_atr": d * (entry - c[i]) / atr_v,
            "band_width_atr": bw[i] / atr_v,
            "band_expansion_atr": (bw[i] - bw[i - 1]) / atr_v,
            "directional_bb_mid_slope_3_atr": d * (mid[i] - mid[i - 3]) / atr_v,
            "atr_percentile_100": float((recent_atr <= atr_v).mean()),
            "atr_ratio_3": atr_v / max(a[i - 3], 1e-12),
            "directional_return_3_atr": ret(3),
            "directional_return_8_atr": ret(8),
            "efficiency_10": abs(c[i] - c[i - 10]) / max(path10, 1e-12),
            "volume_ratio_20": v[i] / max(np.median(v[max(0, i - 19): i + 1]), 1e-12),
            # context features
            "ret_40_atr": ret(40), "ret_160_atr": ret(160), "ret_480_atr": ret(480),
            "sma_dist_160_atr": sma_dist(160), "sma_dist_480_atr": sma_dist(480),
            "bw_pct_120": pct(bw, 120), "bw_pct_480": pct(bw, 480),
            "atr_pct_480": pct(a, 480),
            "vol_ratio_40_480": tr40.mean() / max(tr480.mean(), 1e-12) if len(tr480) >= 240 else np.nan,
            "efficiency_40": eff(40), "efficiency_160": eff(160),
            "range_pos_480": range_pos(480),
            "bars_since_outside": since,
            "same_side_breakouts_80": int(same[lo80:i].sum()),
            "opposite_breakouts_80": int(opp[lo80:i].sum()),
            "hour_utc": dt.hour, "dow": dt.dayofweek,
            "spread_atr": (ac[i] - c[i]) / atr_v,
            "atr_over_price": atr_v / c[i],
            # outcome
            "pnl_gross_atr": pnl, "exit_type": etype, "exit_m15_bar": ebars, "exit_checkpoint_atr": cp,
            "mfe_atr": mfe, "mae_atr": mae,
        })
    df = pd.DataFrame(rows)
    df["exit_bar_time"] = [idx[m15_pos[t] + int(b) - 1] for t, b in zip(df.decision_time, df.exit_m15_bar)]
    df["release_time"] = df.exit_bar_time + pd.Timedelta(minutes=15)
    df["year"] = df.signal_time.dt.year
    df["financing_days"] = [financing_days_held(e, r) for e, r in zip(df.decision_time, df.release_time)]
    df["pnl_cost_atr"] = (
        df.pnl_gross_atr
        - 2.0 * SLIPPAGE_PIPS * pip / df.barrier_atr_h3
        + df.financing_days * ADVERSE_RATE * df.entry_price / (365.0 * df.barrier_atr_h3)
    )
    # causal previous-outcome features
    rel = df.release_time.to_numpy()
    pnl = df.pnl_gross_atr.to_numpy()
    prev1, prev3 = [], []
    for k, dt in enumerate(df.decision_time.to_numpy()):
        done = [pnl[j] for j in range(k) if rel[j] <= dt]
        prev1.append(done[-1] if done else np.nan)
        prev3.append(float(np.mean(done[-3:])) if len(done) >= 3 else np.nan)
    df["prev_resolved_pnl"], df["prev3_resolved_mean"] = prev1, prev3
    sel = select_with_concurrency_cap(df.assign(_i=np.arange(len(df))).set_index("_i", drop=False), 1)
    df["one_position"] = df.index.isin(sel._i.to_numpy())
    df.to_csv(OUT / f"panel_{name}.csv.gz", index=False, compression="gzip")
    res = df[df.exit_type != "CENSORED"]
    g = res.pnl_gross_atr
    pf = g[g > 0].sum() / -g[g < 0].sum()
    print(f"{name}: {len(df)} candidates, censored={int((df.exit_type=='CENSORED').sum())}, gross PF={pf:.3f} net={g.sum():.1f}, {time.time()-t0:.0f}s", flush=True)
    return df


if __name__ == "__main__":
    names = sys.argv[1:] or list(INSTRUMENTS)
    for nm in names:
        build(nm)
