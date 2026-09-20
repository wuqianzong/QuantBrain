"""Round 1: four pre-declared H4 families on the DESIGN window, 7 majors.
E1 regime_trend  (distilled P1/P2): H4 EMA50 vs EMA240 direction AND DI14 ordering;
                 enter at first bar the regime holds while flat; stop 1.5 ATR14;
                 chandelier trail 3 ATR from best close; exit when regime flips.
E2 donchian      55-bar close breakout entry, stop 2 ATR, exit on 20-bar opposite extreme.
E3 squeeze       BB(20,2) width at its 130-bar (about 1 month of H4) minimum within the
                 last 5 bars and close outside the band -> breakout; stop 1.5 ATR; trail 3 ATR.
E4 tsmom_trade   sign agreement of 120/360/720-bar returns (20/60/120 days); enter when all
                 agree while flat; stop 2 ATR; trail 4 ATR; exit when agreement breaks.
Run: python -m research.fx_lab.round1 [design|valid]
"""
from __future__ import annotations
import sys, json
import numpy as np
import pandas as pd
from research.fx_lab.engine import trade_backtest, atr
from research.fx_lab.protocol import run_family, table, placebo, DESIGN, VALID, OUT


def _randomize(long_e, short_e, rng):
    """placebo: keep counts, randomize positions in time."""
    n = len(long_e)
    nl, ns = int(long_e.sum()), int(short_e.sum())
    l = np.zeros(n, bool); s = np.zeros(n, bool)
    l[rng.choice(n, nl, replace=False)] = True
    s[rng.choice(n, ns, replace=False)] = True
    return l, s


def regime_trend(df, pair, stop_mult=1.5, trail_mult=3.0, fast=50, slow=240, flip_exit=True, placebo_rng=None):
    c = df.mid_c
    ema_f, ema_s = c.ewm(span=fast, adjust=False).mean(), c.ewm(span=slow, adjust=False).mean()
    a = atr(df, 14)
    # DI14 (Wilder)
    up = df.mid_h.diff(); dn = -df.mid_l.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0); minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = pd.concat([df.mid_h - df.mid_l, (df.mid_h - c.shift()).abs(), (df.mid_l - c.shift()).abs()], axis=1).max(axis=1)
    atr_w = tr.ewm(alpha=1 / 14, adjust=False).mean()
    pdi = pd.Series(plus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / atr_w
    mdi = pd.Series(minus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / atr_w
    long_regime = (ema_f > ema_s) & (pdi > mdi)
    short_regime = (ema_f < ema_s) & (pdi < mdi)
    le, se = long_regime.values.copy(), short_regime.values.copy()
    if placebo_rng is not None:
        le, se = _randomize(le, se, placebo_rng)
    return trade_backtest(df, le, se, (a * stop_mult).values, (a * trail_mult).values, pair=pair,
                          exit_long=(~long_regime).values if flip_exit else None, exit_short=(~short_regime).values if flip_exit else None)


def donchian(df, pair, n_in=55, n_out=20, stop_mult=2.0, placebo_rng=None):
    c = df.mid_c; a = atr(df, 14)
    hi_in, lo_in = c.rolling(n_in).max().shift(1), c.rolling(n_in).min().shift(1)
    hi_out, lo_out = c.rolling(n_out).max().shift(1), c.rolling(n_out).min().shift(1)
    le, se = (c > hi_in).values, (c < lo_in).values
    if placebo_rng is not None:
        le, se = _randomize(le, se, placebo_rng)
    return trade_backtest(df, le, se, (a * stop_mult).values, None, pair=pair, exit_long=(c < lo_out).values, exit_short=(c > hi_out).values)


def squeeze(df, pair, bb_n=20, look=130, stop_mult=1.5, trail_mult=3.0, placebo_rng=None):
    c = df.mid_c; a = atr(df, 14)
    m = c.rolling(bb_n).mean(); sd = c.rolling(bb_n).std()
    width = (2 * 2 * sd) / m
    squeezed = (width.rolling(look).min() == width).rolling(5).max().fillna(0) > 0
    le, se = (squeezed & (c > m + 2 * sd)).values, (squeezed & (c < m - 2 * sd)).values
    if placebo_rng is not None:
        le, se = _randomize(le, se, placebo_rng)
    return trade_backtest(df, le, se, (a * stop_mult).values, (a * trail_mult).values, pair=pair)


def tsmom_trade(df, pair, lookbacks=(120, 360, 720), stop_mult=2.0, trail_mult=4.0, placebo_rng=None):
    c = df.mid_c; a = atr(df, 14)
    sig = sum(np.sign(c - c.shift(k)) for k in lookbacks)
    long_regime, short_regime = sig == len(lookbacks), sig == -len(lookbacks)
    le, se = long_regime.values.copy(), short_regime.values.copy()
    if placebo_rng is not None:
        le, se = _randomize(le, se, placebo_rng)
    return trade_backtest(df, le, se, (a * stop_mult).values, (a * trail_mult).values, pair=pair,
                          exit_long=(~long_regime).values, exit_short=(~short_regime).values)


FAMILIES = {"regime_trend": regime_trend, "donchian": donchian, "squeeze": squeeze, "tsmom_trade": tsmom_trade}

if __name__ == "__main__":
    w = VALID if (len(sys.argv) > 1 and sys.argv[1] == "valid") else DESIGN
    OUT.mkdir(parents=True, exist_ok=True)
    report = {}
    for name, fn in FAMILIES.items():
        res = run_family(fn, "H4", w)
        print(table(res, f"{name} H4 {w}"), flush=True)
        report[name] = {"portfolio": res["portfolio"], "per_pair": res["per_pair"]}
    (OUT / f"round1_{w[0][:4]}.json").write_text(json.dumps(report, indent=1, default=str))
