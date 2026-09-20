"""Round 3: slow carry / trend / combination on 28 G10 pairs, D1, 2005-2026.
Position mode, vol-scaled, weekly rebalance (Friday close -> held next week),
cost = half spread on |dw| (D1-close spread, which is 2-3x the intraday spread,
so this is conservative), financing = w*(i_base - i_quote) - |w|*markup,
markup 0.8%/yr per side (inferred from OANDA's current long/short rates).
Windows (pre-declared for D1): DESIGN 2005-01..2016-12, VALID 2017-01..2026-09.
Signals (all decided at Friday close, applied from Monday):
  tsmom   mean of sign(r_60, r_120, r_250)                         in {-1,-1/3,1/3,1}
  carry   z_base - z_quote, z = currency rate rank demeaned, scaled to [-1,1];
          dead-band: 0 if |i_base - i_quote| < 1.6% (the round-trip markup)
  agree   tsmom where sign(tsmom) == sign(carry) else 0
  blend   0.5*tsmom + 0.5*carry
Per-pair vol target 10%/yr (EWM 40d), portfolio scaled ex-ante to 10%/yr.
Run: python -m research.fx_lab.round3
"""
from __future__ import annotations
import json, re, glob, os
import numpy as np
import pandas as pd
from research.fx_lab.rates import rate_series, CCY
from research.fx_lab.protocol import OUT

ROOT = OUT.parents[1]
RAW = ROOT / "artifacts" / "oanda_universe_d1" / "raw"
G8 = set(CCY)
MARKUP = 0.008
DESIGN = ("2005-01-01", "2017-01-01"); VALID = ("2017-01-01", "2026-09-05")


def load_universe():
    pairs = sorted({os.path.basename(f)[:7] for f in glob.glob(str(RAW / "*_d1_bid.csv.gz"))
                    if re.fullmatch(r"[A-Z]{3}_[A-Z]{3}", os.path.basename(f)[:7])})
    pairs = [p for p in pairs if p[:3] in G8 and p[4:] in G8]
    mid, spread = {}, {}
    for p in pairs:
        b = pd.read_csv(RAW / f"{p}_d1_bid.csv.gz"); a = pd.read_csv(RAW / f"{p}_d1_ask.csv.gz")
        t = pd.to_datetime(b.time).dt.tz_localize(None).dt.normalize()
        m = pd.Series((b.close.values + a.close.values) / 2, index=t)
        s = pd.Series((a.close.values - b.close.values), index=t)
        m = m[~m.index.duplicated()]; s = s[~s.index.duplicated()]
        mid[p] = m; spread[p] = s
    M = pd.DataFrame(mid).sort_index(); S = pd.DataFrame(spread).sort_index()
    M = M[M.index.dayofweek < 5]; S = S.reindex(M.index)
    return M.ffill(), (S / M).ffill()


def backtest(M: pd.DataFrame, SREL: pd.DataFrame, signal: pd.DataFrame, rates: pd.DataFrame, markup=MARKUP, pair_vol=0.10, port_vol=0.10, rebalance="W-FRI"):
    ret = M.pct_change()
    vol = ret.ewm(span=40, min_periods=30).std() * np.sqrt(252)
    w_raw = (signal * (pair_vol / vol)).clip(-3, 3)
    # rebalance weekly: weights decided at Friday close, held from next day
    is_reb = pd.Series(ret.index, index=ret.index).dt.dayofweek == 4
    w_reb = w_raw.where(is_reb).ffill().shift(1).fillna(0.0)
    gross = (w_reb * ret).sum(axis=1)
    # ex-ante portfolio scaling on trailing 60d gross vol
    scale = (port_vol / (gross.ewm(span=60, min_periods=40).std() * np.sqrt(252))).clip(0, 5).shift(1).fillna(0.0)
    w = w_reb.mul(scale, axis=0)
    gross = (w * ret).sum(axis=1)
    dw = w.diff().abs().fillna(0.0)
    cost = (dw * SREL / 2).sum(axis=1)
    base = [p[:3] for p in M.columns]; quote = [p[4:] for p in M.columns]
    diff = (rates[base].values - rates[quote].values) / 100.0
    fin = (w.values * diff - np.abs(w.values) * markup).sum(axis=1) / 252.0
    fin = pd.Series(fin, index=ret.index)
    net = gross - cost - fin * 0 - fin  # financing already signed (positive = received)
    return pd.DataFrame({"gross": gross, "cost": cost, "fin": fin, "net": gross - cost + fin, "turnover": dw.sum(axis=1)})


def stats(r: pd.Series, w: tuple) -> dict:
    x = r.loc[w[0]:w[1]].dropna()
    if len(x) < 50: return {}
    mu, sd = x.mean(), x.std()
    eq = x.cumsum(); dd = (eq - eq.cummax()).min()
    yrs = x.groupby(x.index.year).sum()
    return {"sharpe": round(mu / sd * np.sqrt(252), 2), "ann_ret": round(mu * 252 * 100, 2), "max_dd": round(-dd * 100, 1),
            "years_pos": f"{int((yrs > 0).sum())}/{len(yrs)}", "t": round(mu / sd * np.sqrt(len(x)), 2)}


def signals(M, rates):
    r = lambda k: M / M.shift(k) - 1
    tsmom = (np.sign(r(60)) + np.sign(r(120)) + np.sign(r(250))) / 3.0
    base = [p[:3] for p in M.columns]; quote = [p[4:] for p in M.columns]
    z = rates.rank(axis=1); z = z.sub(z.mean(axis=1), axis=0); z = z / z.abs().max(axis=1).values[:, None]
    carry = pd.DataFrame(z[base].values - z[quote].values, index=M.index, columns=M.columns) / 2.0
    diff = pd.DataFrame(rates[base].values - rates[quote].values, index=M.index, columns=M.columns)
    carry = carry.where(diff.abs() >= 1.6, 0.0)
    agree = tsmom.where(np.sign(tsmom) == np.sign(carry), 0.0)
    blend = 0.5 * tsmom + 0.5 * carry
    return {"tsmom": tsmom, "carry": carry, "agree": agree, "blend": blend}


if __name__ == "__main__":
    M, SREL = load_universe()
    rates = rate_series(M.index)
    print("pairs:", len(M.columns), M.index[0].date(), M.index[-1].date())
    sig = signals(M, rates)
    rows = []
    for name, s in sig.items():
        for mk, lab in ((MARKUP, "net(markup .8%)"), (0.0, "net(no markup)")):
            bt = backtest(M, SREL, s, rates, markup=mk)
            for wname, w in (("DESIGN 05-16", DESIGN), ("VALID 17-26", VALID), ("ALL", ("2005-01-01", "2026-09-05"))):
                st = stats(bt.net, w); g = stats(bt.gross, w)
                rows.append({"signal": name, "cost": lab, "window": wname, **{k: v for k, v in st.items()}, "gross_sharpe": g.get("sharpe"),
                             "avg_turnover_wk": round(bt.turnover.loc[w[0]:w[1]].mean() * 5, 3)})
    df = pd.DataFrame(rows)
    print(df.to_string(index=False))
    df.to_csv(OUT / "round3_d1_carry_trend.csv", index=False)
