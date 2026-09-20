"""Round 5: mean reversion, pre-declared. DESIGN 2015-02..2020-12, VALID 2021-01..2026-09.
M1 pairs_cross    synthetic crosses from USD legs, H4; z = (log ratio - SMA120)/SD120; enter |z|>=2 against, exit z=0,
                  time 120 bars, blow-out |z|>=4; cost = both legs' half spreads + 0.1 pip slip per leg on each change.
M2 h1_zscore      H1 z(48) on 7 majors; long z<=-2 / short z>=2; exit when z crosses 0 or 24 bars; stop 2.5 x ATR(H1,14).
                  Variants: unfiltered, and only when D1 ADX(14) < 20 (lagged one day).
M3 overnight_fade M15: move from 21:00 close to 00:00 close; if |move| >= 2 x its trailing 20-day median, fade at 00:00,
                  exit at 03:00 or when back at the 21:00 close; stop = 1 x |move|.
M4 daily_exhaust  D1 bar (21:00 buckets) with range >= 1.5 x ATR(20) and close in the extreme 20% of the range; fade from the
                  08:00 UTC H1 open next day, hold 24 bars, stop 1 x ATR(20).
Run: python -m research.fx_lab.round5_meanrev [design|valid]
"""
from __future__ import annotations
import sys
import numpy as np, pandas as pd
from research.fx_lab.data import bars, MAJORS
from research.fx_lab.engine import trade_backtest, atr, summarize, daily_from_trades
from research.fx_lab.protocol import window, clip_trades, table, run_family

DESIGN, VALID = ("2015-02-01", "2021-01-01"), ("2021-01-01", "2026-09-05")
CROSSES = {"AUD_NZD": ("AUD_USD", "NZD_USD", 1), "EUR_GBP": ("EUR_USD", "GBP_USD", 1), "EUR_CHF": ("EUR_USD", "USD_CHF", -1),
           "GBP_CHF": ("GBP_USD", "USD_CHF", -1), "AUD_CAD": ("AUD_USD", "USD_CAD", -1), "NZD_CAD": ("NZD_USD", "USD_CAD", -1), "CAD_CHF": ("USD_CAD", "USD_CHF", 2)}


def synthetic(name):
    a, b, mode = CROSSES[name]; A, Bb = bars(a, "H4"), bars(b, "H4")
    idx = A.index.intersection(Bb.index); A, Bb = A.loc[idx], Bb.loc[idx]
    la, lb = np.log(A.mid_c), np.log(Bb.mid_c)
    if mode == 1: lr = la - lb            # AUD/NZD = AUDUSD / NZDUSD
    elif mode == -1: lr = la + lb         # EUR/CHF = EURUSD * USDCHF
    else: lr = lb - la                    # CAD/CHF = USDCHF / USDCAD
    cost = (A.spread / A.mid_c / 2 + 0.1e-4 / A.mid_c) + (Bb.spread / Bb.mid_c / 2 + 0.1 * (0.01 if b.endswith("JPY") else 1e-4) / Bb.mid_c)
    return pd.DataFrame({"lr": lr, "cost": cost})


def pairs_cross(w, n=120, z_in=2.0, z_out=0.0, z_stop=4.0, tmax=120):
    rows, dailies = [], []
    for name in CROSSES:
        d = window(synthetic(name), w, 300); z = (d.lr - d.lr.rolling(n).mean()) / d.lr.rolling(n).std()
        lr, cost, zv = d.lr.values, d.cost.values, z.values
        pos = 0; t0 = 0; pnl = np.zeros(len(d)); trades = []
        for t in range(1, len(d) - 1):
            if pos != 0:
                pnl[t] = pos * (lr[t] - lr[t - 1])
                done = (pos > 0 and zv[t] >= z_out) or (pos < 0 and zv[t] <= -z_out) or abs(zv[t]) >= z_stop or (t - t0) >= tmax
                if done:
                    pnl[t] -= cost[t]; trades.append((d.index[t0], d.index[t], pos, pnl[t0:t + 1].sum())); pos = 0
            if pos == 0 and not np.isnan(zv[t]) and abs(zv[t]) >= z_in and abs(zv[t]) < z_stop:
                pos = -1 if zv[t] > 0 else 1; t0 = t; pnl[t] -= cost[t]
        s = pd.Series(pnl, index=d.index); s = s.loc[w[0]:w[1]]
        daily = (s.groupby(s.index.floor("1D")).sum() * 1e4)   # bp per unit notional
        tr = pd.DataFrame(trades, columns=["entry", "exit", "side", "pnl"]); tr = tr[(tr.entry >= pd.Timestamp(w[0], tz="UTC")) & (tr.entry < pd.Timestamp(w[1], tz="UTC"))]
        dd = daily.cumsum() - daily.cumsum().cummax()
        rows.append({"cross": name, "trades": len(tr), "win": round((tr.pnl > 0).mean(), 2) if len(tr) else None, "mean_bp": round(tr.pnl.mean() * 1e4, 1) if len(tr) else None,
                     "sharpe": round(daily.mean() / daily.std() * np.sqrt(252), 2), "total_bp": round(daily.sum(), 0), "maxdd_bp": round(-dd.min(), 0)})
        dailies.append(daily.rename(name))
    D = pd.concat(dailies, axis=1).fillna(0); port = D.mean(axis=1)
    yrs = port.groupby(port.index.year).sum().round(0).to_dict()
    print(pd.DataFrame(rows).to_string(index=False)); print(f"  portfolio sharpe {port.mean()/port.std()*np.sqrt(252):+.2f}  yearly bp {yrs}")


def _d1_adx(pair):
    d = bars(pair, "D1"); h, l, c = d.mid_h, d.mid_l, d.mid_c
    up = h.diff(); dn = -l.diff(); pdm = np.where((up > dn) & (up > 0), up, 0.0); mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1); a = tr.ewm(alpha=1 / 14, adjust=False).mean()
    pdi = pd.Series(pdm, index=d.index).ewm(alpha=1 / 14, adjust=False).mean() / a; mdi = pd.Series(mdm, index=d.index).ewm(alpha=1 / 14, adjust=False).mean() / a
    dx = ((pdi - mdi).abs() / (pdi + mdi)).ewm(alpha=1 / 14, adjust=False).mean() * 100
    dx.index = dx.index + pd.Timedelta(hours=24)   # known one day later
    return dx


def h1_zscore(df, pair, n=48, z_in=2.0, stop_mult=2.5, tmax=24, adx_filter=None, placebo_rng=None):
    c = df.mid_c; z = (c - c.rolling(n).mean()) / c.rolling(n).std(); a = atr(df, 14)
    le, se = (z <= -z_in), (z >= z_in)
    if adx_filter is not None:
        adx = _d1_adx(pair).reindex(df.index, method="ffill"); ok = adx < adx_filter; le, se = le & ok, se & ok
    return trade_backtest(df, le.values, se.values, (a * stop_mult).values, None, time_stop_bars=tmax, pair=pair, exit_long=(z >= 0).values, exit_short=(z <= 0).values)


def overnight_fade(df, pair, k=2.0, placebo_rng=None):
    idx = df.index; c = df.mid_c
    day = (idx - pd.Timedelta(hours=21)).floor("1D")
    c21 = c.where((idx.hour == 20) & (idx.minute == 45)).ffill()                           # most recent 21:00 close (causal)
    at00 = (idx.hour == 23) & (idx.minute == 45)                                            # the bar closing at 00:00
    move = (c - c21).where(at00)
    med = move.abs().dropna().rolling(20).median().shift(1).reindex(idx).ffill()            # excludes the current move
    big = move.abs() >= k * med
    le, se = (big & (move < 0)).fillna(False).values, (big & (move > 0)).fillna(False).values
    stop = move.abs().fillna(0).values
    back_l = (df.mid_h >= c21).values; back_s = (df.mid_l <= c21).values
    ex = ((idx.hour == 2) & (idx.minute == 45))
    return trade_backtest(df, le, se, stop, None, time_stop_bars=14, pair=pair, exit_long=(back_l | ex), exit_short=(back_s | ex))


def daily_exhaust(df, pair, placebo_rng=None):
    d1 = bars(pair, "D1"); rng_ = d1.mid_h - d1.mid_l; a20 = atr(d1, 20)
    posn = (d1.mid_c - d1.mid_l) / rng_.replace(0, np.nan)
    wide = rng_ >= 1.5 * a20
    lo, hi = (wide & (posn <= 0.2)), (wide & (posn >= 0.8))
    sig_time = d1.index + pd.Timedelta(hours=34)   # 21:00 bucket start -> 08:00 UTC next day (signal at the 07:00 H1 close)
    le = pd.Series(False, index=df.index); se = pd.Series(False, index=df.index)
    stop = pd.Series(np.nan, index=df.index)
    for t, flag_l, flag_h, a in zip(sig_time, lo, hi, a20):
        i = df.index.searchsorted(t) - 1
        if 0 <= i < len(df):
            if flag_l: le.iloc[i] = True
            if flag_h: se.iloc[i] = True
            stop.iloc[i] = a
    return trade_backtest(df, le.values, se.values, stop.values, None, time_stop_bars=24, pair=pair)


if __name__ == "__main__":
    w = VALID if (len(sys.argv) > 1 and sys.argv[1] == "valid") else DESIGN
    print(f"\n== M1 pairs_cross H4 {w}"); pairs_cross(w)
    for name, fn, rule, warm, kw in (("M2 h1_zscore unfiltered", h1_zscore, "H1", 200, {}), ("M2 h1_zscore ADX<20", h1_zscore, "H1", 200, {"adx_filter": 20.0}),
                                     ("M3 overnight_fade", overnight_fade, "M15", 2500, {}), ("M4 daily_exhaust", daily_exhaust, "H1", 200, {})):
        res = run_family(fn, rule, w, warmup_bars=warm, **kw); print(table(res, f"{name} {w}"), flush=True)
