"""Round 6: (A) M5/M15 surge-following, (B) double bottom / double top reversal. Pre-declared; see docstrings."""
from __future__ import annotations
import sys
import numpy as np, pandas as pd
from research.oanda_profile5.timeframe_sweep import _frame
from research.fx_lab.data import bars, MAJORS
from research.fx_lab.engine import trade_backtest, atr, summarize, daily_from_trades
from research.fx_lab.protocol import window, clip_trades, run_family, table

def m5_eurusd():
    bid = _frame("artifacts/oanda_rule_based/raw/m5_bid.csv.gz"); ask = _frame("artifacts/oanda_rule_based/raw/m5_ask.csv.gz"); ix = bid.index.intersection(ask.index); bid, ask = bid.loc[ix], ask.loc[ix]
    df = pd.DataFrame({"bo": bid.open, "bh": bid.high, "bl": bid.low, "bc": bid.close, "ao": ask.open, "ah": ask.high, "al": ask.low, "ac": ask.close, "vol": bid.volume}).astype(float)
    for c in ("o", "h", "l", "c"): df[f"mid_{c}"] = (df[f"b{c}"] + df[f"a{c}"]) / 2
    df["spread"] = df.ac - df.bc; return df

NEWS_MIN = [(8, 30), (12, 30), (14, 0), (18, 0)]
def near_news(idx, tol=30):
    m = np.zeros(len(idx), bool); mins = idx.hour * 60 + idx.minute
    for h, mm in NEWS_MIN: m |= np.abs(mins - (h * 60 + mm)) <= tol
    return m

def surge(df, pair, k=1, mult=3.0, hold=12, stop_mult=1.0, confirm=None, news=None, zero_cost=False, placebo_rng=None):
    d = df
    if zero_cost:
        d = df.copy()
        for b, a in (("bo", "ao"), ("bh", "ah"), ("bl", "al"), ("bc", "ac")): m = (d[b] + d[a]) / 2; d[b] = m; d[a] = m
    c = d.mid_c; a = atr(d, 14).shift(1); move = c - c.shift(k)
    le, se = move >= mult * a, move <= -mult * a
    if confirm == "close_extreme":
        rng_h, rng_l = d.mid_h.rolling(k).max(), d.mid_l.rolling(k).min(); posn = (c - rng_l) / (rng_h - rng_l).replace(0, np.nan)
        le, se = le & (posn >= 0.8), se & (posn <= 0.2)
    elif confirm == "volume":
        vr = d.vol / d.vol.rolling(288).median(); le, se = le & (vr >= 2), se & (vr >= 2)
    elif confirm == "range_break":
        le, se = le & (c > d.mid_h.rolling(24).max().shift(k)), se & (c < d.mid_l.rolling(24).min().shift(k))
    if news is not None:
        nn = near_news(d.index); le, se = (le & nn) if news else (le & ~nn), (se & nn) if news else (se & ~nn)
    roll = (d.index.hour >= 21) | (d.index.hour < 1); le, se = le & ~roll, se & ~roll
    return trade_backtest(d, le.fillna(False).values, se.fillna(False).values, (a * stop_mult).values, None, time_stop_bars=hold, pair=pair, slip_pips=0.0 if zero_cost else 0.1)

def zigzag_lows_highs(h, l, a, thr=2.0):
    """swing points with an ATR-threshold zigzag; returns lists of (index, price) for lows and highs."""
    lows, highs = [], []; mode = 0; ext_i = 0; ext_p = h.iloc[0]
    hv, lv, av = h.values, l.values, a.values
    for i in range(1, len(h)):
        if mode >= 0:   # looking for a high (uptrend leg) or undecided
            if hv[i] > ext_p or mode == 0 and hv[i] >= ext_p: ext_p, ext_i = hv[i], i; mode = 1
            elif ext_p - lv[i] >= thr * av[i]:
                highs.append((ext_i, ext_p)); mode = -1; ext_p, ext_i = lv[i], i
        else:
            if lv[i] < ext_p: ext_p, ext_i = lv[i], i
            elif hv[i] - ext_p >= thr * av[i]:
                lows.append((ext_i, ext_p)); mode = 1; ext_p, ext_i = hv[i], i
    return lows, highs

def double_pattern(df, pair, tol=0.5, min_sep=10, max_sep=60, stop_pad=0.5, tmax=100, placebo_rng=None):
    a = atr(df, 14); lows, highs = zigzag_lows_highs(df.mid_h, df.mid_l, a.bfill())
    n = len(df); le = np.zeros(n, bool); se = np.zeros(n, bool); stop = np.full(n, np.nan); tgt_l = np.full(n, np.nan); tgt_s = np.full(n, np.nan)
    hv, lv, cv, av = df.mid_h.values, df.mid_l.values, df.mid_c.values, a.values
    # double bottoms
    for j in range(1, len(lows)):
        (i1, p1), (i2, p2) = lows[j - 1], lows[j]
        if not (min_sep <= i2 - i1 <= max_sep) or abs(p1 - p2) > tol * av[i2]: continue
        neck = hv[i1:i2 + 1].max(); confirm_i = i2 + 1
        # pattern is only known after the second low is confirmed by the zigzag (a 2-ATR rise); find first close above the neckline after that
        for t in range(i2 + 1, min(n - 1, i2 + max_sep)):
            if cv[t] > neck:
                le[t] = True; stop[t] = cv[t] - (min(p1, p2) - stop_pad * av[t]); tgt_l[t] = neck + (neck - min(p1, p2)); break
            if lv[t] < min(p1, p2): break
    for j in range(1, len(highs)):
        (i1, p1), (i2, p2) = highs[j - 1], highs[j]
        if not (min_sep <= i2 - i1 <= max_sep) or abs(p1 - p2) > tol * av[i2]: continue
        neck = lv[i1:i2 + 1].min()
        for t in range(i2 + 1, min(n - 1, i2 + max_sep)):
            if cv[t] < neck:
                se[t] = True; stop[t] = (max(p1, p2) + stop_pad * av[t]) - cv[t]; tgt_s[t] = neck - (max(p1, p2) - neck); break
            if hv[t] > max(p1, p2): break
    # target as exit flag: exit at close once the bar's extreme reaches the target (conservative)
    tl = pd.Series(tgt_l).ffill().values; ts = pd.Series(tgt_s).ffill().values
    exit_long = (hv >= tl); exit_short = (lv <= ts)
    return trade_backtest(df, le, se, stop, None, time_stop_bars=tmax, pair=pair, exit_long=np.nan_to_num(exit_long).astype(bool), exit_short=np.nan_to_num(exit_short).astype(bool))

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which in ("all", "surge"):
        df = m5_eurusd(); D, V = ("2019-01-01", "2022-01-01"), ("2022-01-01", "2026-09-05")
        print("== (A) EUR/USD M5 surge-following; columns: trades meanR win pf sharpe totalR")
        arms = [("k1 3ATR hold12", dict(k=1)), ("k3 3ATR hold12", dict(k=3)), ("k1 hold6", dict(k=1, hold=6)), ("k1 hold24", dict(k=1, hold=24)), ("k1 close_extreme", dict(k=1, confirm="close_extreme")),
                ("k1 volume>=2x", dict(k=1, confirm="volume")), ("k1 range_break", dict(k=1, confirm="range_break")), ("k1 news-time only", dict(k=1, news=True)), ("k1 non-news only", dict(k=1, news=False)),
                ("k1 ZERO COST", dict(k=1, zero_cost=True)), ("k3 ZERO COST", dict(k=3, zero_cost=True))]
        for name, kw in arms:
            out = []
            for wn, w in (("design", D), ("valid", V)):
                tr = clip_trades(surge(window(df, w, 300), "EUR_USD", **kw), w); s = summarize(daily_from_trades(tr), tr)
                out.append(f"{wn}: {s.get('trades',0):5d} {s.get('mean_r',0):+.3f} {s.get('win',0):.2f} {s.get('pf',0):.2f} {s['sharpe']:+.2f} {s['total']:+.1f}")
            print(f"  {name:20s} | " + " | ".join(out))
        print("\n== (A2) M15 surge k1 3ATR hold12, 7 majors, protocol windows")
        for wn, w in (("design", ("2015-02-01", "2021-01-01")), ("valid", ("2021-01-01", "2026-09-05"))):
            res = run_family(surge, "M15", w, warmup_bars=300, k=1); print(table(res, f"M15 surge {wn}"))
    if which in ("all", "wm"):
        print("\n== (B) double bottom / top, 7 majors")
        for rule in ("H4", "H1"):
            for wn, w in (("design", ("2015-02-01", "2021-01-01")), ("valid", ("2021-01-01", "2026-09-05"))):
                res = run_family(double_pattern, rule, w, warmup_bars=300); print(table(res, f"double pattern {rule} {wn}"))
