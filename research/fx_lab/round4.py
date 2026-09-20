"""Round 4: multi-timeframe trend (H4 regime + H1 trigger) and a cost-efficiency filter. DESIGN window, 7 majors.
M1 mtf_breakout   H4 regime (EMA50 vs EMA240 & DI14 ordering, ffilled to H1) AND H1 close breaks the prior 24-bar
                  high (low for shorts); stop 1.5 x H4 ATR14; trail 3 x H4 ATR from best close; exit on regime flip.
M2 mtf_macd       Same regime; trigger = H1 MACD(12,26,9) histogram crossing above 0 (below 0 for shorts).
M3 mtf_breakout + cost filter: only take entries when 1.5 x H4 ATR >= 15 x current spread.
Run: python -m research.fx_lab.round4 [design|valid]
"""
from __future__ import annotations
import sys
import numpy as np
import pandas as pd
from research.fx_lab.data import bars, MAJORS
from research.fx_lab.engine import trade_backtest, atr
from research.fx_lab.protocol import run_family, table, DESIGN, VALID, window, clip_trades
from research.fx_lab.engine import summarize, daily_from_trades

H4 = {}


def h4_regime(pair):
    if pair in H4:
        return H4[pair]
    df = bars(pair, "H4"); c = df.mid_c
    ema_f, ema_s = c.ewm(span=50, adjust=False).mean(), c.ewm(span=240, adjust=False).mean()
    up = df.mid_h.diff(); dn = -df.mid_l.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0); minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = pd.concat([df.mid_h - df.mid_l, (df.mid_h - c.shift()).abs(), (df.mid_l - c.shift()).abs()], axis=1).max(axis=1)
    atr_w = tr.ewm(alpha=1 / 14, adjust=False).mean()
    pdi = pd.Series(plus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / atr_w
    mdi = pd.Series(minus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / atr_w
    out = pd.DataFrame({"long": (ema_f > ema_s) & (pdi > mdi), "short": (ema_f < ema_s) & (pdi < mdi), "atr": atr(df, 14)})
    # H4 bar labelled by start time; its values are known at start+4h. Shift the index so ffill onto H1 uses only completed bars.
    out.index = out.index + pd.Timedelta(hours=4)
    H4[pair] = out
    return out


def _mtf(df, pair, trigger, stop_mult=1.5, trail_mult=3.0, cost_filter=None, placebo_rng=None):
    reg = h4_regime(pair).reindex(df.index, method="ffill")
    long_r, short_r, a4 = reg.long.fillna(False).astype(bool), reg.short.fillna(False).astype(bool), reg.atr
    c = df.mid_c
    if trigger == "breakout":
        tl, ts = c > c.rolling(24).max().shift(1), c < c.rolling(24).min().shift(1)
    else:
        m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean(); h = m - m.ewm(span=9, adjust=False).mean()
        tl, ts = (h > 0) & (h.shift(1) <= 0), (h < 0) & (h.shift(1) >= 0)
    le, se = (long_r & tl), (short_r & ts)
    if cost_filter is not None:
        ok = (stop_mult * a4) >= cost_filter * df.spread
        le, se = le & ok, se & ok
    le, se = le.values, se.values
    if placebo_rng is not None:
        n = len(le); nl, ns = int(le.sum()), int(se.sum()); le = np.zeros(n, bool); se = np.zeros(n, bool)
        le[placebo_rng.choice(n, nl, replace=False)] = True; se[placebo_rng.choice(n, ns, replace=False)] = True
    return trade_backtest(df, le, se, (a4 * stop_mult).values, (a4 * trail_mult).values, pair=pair,
                          exit_long=(~long_r).values, exit_short=(~short_r).values)


def mtf_breakout(df, pair, **k): return _mtf(df, pair, "breakout", **k)
def mtf_macd(df, pair, **k): return _mtf(df, pair, "macd", **k)
def mtf_breakout_cf(df, pair, **k): return _mtf(df, pair, "breakout", cost_filter=15.0, **k)


FAMILIES = {"mtf_breakout": mtf_breakout, "mtf_macd": mtf_macd, "mtf_breakout_costfilter15": mtf_breakout_cf}

if __name__ == "__main__":
    w = VALID if (len(sys.argv) > 1 and sys.argv[1] == "valid") else DESIGN
    for name, fn in FAMILIES.items():
        res = run_family(fn, "H1", w, warmup_bars=200)
        print(table(res, f"{name} H1 {w}"), flush=True)
