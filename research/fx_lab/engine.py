"""FX lab backtest engines.

Two modes, both on bid/ask bars from research.fx_lab.data:

1. position_backtest: continuous target position p_t in units of "risk
   fraction" decided at bar t close and held from bar t+1 open to bar t+2 open
   (i.e. executed at the next bar's open). Fills: buys at ask open, sells at
   bid open. P&L per bar = pos * (mid_open[t+2] - mid_open[t+1]) minus the
   half-spread on each unit of position change (crossing from mid to ask/bid).
   Returns are in price units per 1.0 position, normalized by a per-pair vol
   scale so pairs are comparable; sizing happens outside.

2. trade_backtest (numba): discrete trades with an initial stop, an optional
   trailing stop rule and an optional time stop, one position per pair.
   Entry at next bar open (ask for long, bid for short) plus slippage; stop
   fills at the stop price (stop-first when both stop and target touch in a
   bar) plus slippage. Signals: long_entry[t], short_entry[t] booleans
   decided at bar t close. Stops in price units are provided per bar.

Metrics are computed from a daily P&L series in "R" units for trade mode and
in vol-normalized return units for position mode.
"""
from __future__ import annotations
import math
import numpy as np
import pandas as pd
from numba import njit

SLIP_PIPS = 0.1


def _pip(pair: str) -> float:
    return 0.01 if pair.endswith("JPY") else 0.0001


# ---------------------------------------------------------------- position mode
def position_backtest(df: pd.DataFrame, pos: pd.Series, pair: str, slip_pips: float = SLIP_PIPS) -> pd.DataFrame:
    """pos: target position (any real), indexed like df, decided at close of bar t.
    Executed at open of bar t+1, P&L accrues from open t+1 to open t+2.
    Returns a frame with columns: pos_held, gross, cost, net (price units per 1.0 pos)."""
    p = pos.reindex(df.index).fillna(0.0).astype(float)
    held = p.shift(1).fillna(0.0)               # position held during bar t (opened at open of t)
    mid_o = df.mid_o
    ret = mid_o.shift(-1) - mid_o                # open t -> open t+1
    gross = held * ret
    dpos = (held - held.shift(1).fillna(0.0)).abs()
    half_spread = (df.ao - df.bo) / 2.0 + slip_pips * _pip(pair)
    cost = dpos * half_spread                    # paid at open of t when position changes
    out = pd.DataFrame({"pos_held": held, "gross": gross, "cost": cost, "net": gross - cost})
    return out.iloc[:-1]


# ------------------------------------------------------------------- trade mode
@njit(cache=True)
def _trade_loop(bo, bh, bl, bc, ao, ah, al, ac,
                long_entry, short_entry, stop_dist, trail_dist, time_stop_bars,
                slip, break_even_r, exit_long, exit_short):
    n = len(bo)
    # outputs
    max_trades = n
    t_entry = np.empty(max_trades, np.int64); t_exit = np.empty(max_trades, np.int64)
    side = np.empty(max_trades, np.int64); entry_px = np.empty(max_trades); exit_px = np.empty(max_trades)
    risk = np.empty(max_trades); reason = np.empty(max_trades, np.int64); mfe = np.empty(max_trades)
    k = 0
    in_pos = 0; ep = 0.0; sl = 0.0; r0 = 0.0; te = 0; best = 0.0; pending = 0; pend_stop = 0.0
    for t in range(n):
        # 1) execute pending entry at this bar's open
        if pending != 0:
            if pending > 0:
                ep = ao[t] + slip; sl = ep - pend_stop
            else:
                ep = bo[t] - slip; sl = ep + pend_stop
            in_pos = pending; r0 = pend_stop; te = t; best = ep; pending = 0
        # 2) manage open position within bar t
        if in_pos != 0:
            done = 0
            if in_pos > 0:
                if bl[t] <= sl:
                    px = min(bo[t], sl) - slip; done = 1
                elif exit_long[t]:
                    px = bc[t] - slip; done = 3
            else:
                if ah[t] >= sl:
                    px = max(ao[t], sl) + slip; done = 1
                elif exit_short[t]:
                    px = ac[t] + slip; done = 3
            if done == 0 and time_stop_bars > 0 and (t - te) >= time_stop_bars:
                px = (bc[t] - slip) if in_pos > 0 else (ac[t] + slip); done = 2
            if done:
                t_entry[k] = te; t_exit[k] = t; side[k] = in_pos; entry_px[k] = ep; exit_px[k] = px
                risk[k] = r0; reason[k] = done; mfe[k] = (best - ep) / r0 if in_pos > 0 else (ep - best) / r0
                k += 1; in_pos = 0
            else:
                # update trailing stop from this bar's close (applies from next bar)
                if in_pos > 0:
                    if bc[t] > best: best = bc[t]
                    if trail_dist[t] > 0:
                        cand = best - trail_dist[t]
                        if cand > sl: sl = cand
                    if break_even_r > 0 and (bc[t] - ep) >= break_even_r * r0 and sl < ep: sl = ep
                else:
                    if ac[t] < best: best = ac[t]
                    if trail_dist[t] > 0:
                        cand = best + trail_dist[t]
                        if cand < sl: sl = cand
                    if break_even_r > 0 and (ep - ac[t]) >= break_even_r * r0 and sl > ep: sl = ep
        # 3) new signal at close of bar t -> pending for open of t+1
        if in_pos == 0 and pending == 0 and t < n - 1:
            if long_entry[t] and stop_dist[t] > 0:
                pending = 1; pend_stop = stop_dist[t]
            elif short_entry[t] and stop_dist[t] > 0:
                pending = -1; pend_stop = stop_dist[t]
    return t_entry[:k], t_exit[:k], side[:k], entry_px[:k], exit_px[:k], risk[:k], reason[:k], mfe[:k]


def trade_backtest(df: pd.DataFrame, long_entry, short_entry, stop_dist, trail_dist=None, time_stop_bars: int = 0,
                   pair: str = "EUR_USD", slip_pips: float = SLIP_PIPS, break_even_r: float = 0.0,
                   exit_long=None, exit_short=None) -> pd.DataFrame:
    n = len(df)
    z = np.zeros(n)
    f = np.zeros(n, dtype=np.bool_)
    arr = lambda x: np.ascontiguousarray(np.asarray(x, dtype=float))
    barr = lambda x: np.ascontiguousarray(np.asarray(x, dtype=bool))
    res = _trade_loop(arr(df.bo), arr(df.bh), arr(df.bl), arr(df.bc), arr(df.ao), arr(df.ah), arr(df.al), arr(df.ac),
                      barr(long_entry), barr(short_entry), arr(np.nan_to_num(stop_dist)),
                      arr(np.nan_to_num(trail_dist)) if trail_dist is not None else z, int(time_stop_bars),
                      slip_pips * _pip(pair), float(break_even_r),
                      barr(exit_long) if exit_long is not None else f, barr(exit_short) if exit_short is not None else f)
    t_entry, t_exit, side, ep, xp, risk, reason, mfe = res
    idx = df.index
    out = pd.DataFrame({"entry_time": idx[t_entry], "exit_time": idx[t_exit], "side": side, "entry_px": ep, "exit_px": xp,
                        "risk": risk, "reason": reason, "mfe_r": mfe})
    out["pnl"] = out.side * (out.exit_px - out.entry_px)
    out["r"] = out.pnl / out.risk
    out["bars"] = t_exit - t_entry
    out["pair"] = pair
    return out


# ---------------------------------------------------------------------- metrics
def daily_from_trades(trades: pd.DataFrame, col: str = "r") -> pd.Series:
    if trades.empty:
        return pd.Series(dtype=float)
    s = trades.groupby(trades.exit_time.dt.floor("1D"))[col].sum()
    return s


def summarize(daily: pd.Series, trades: pd.DataFrame | None = None, periods_per_year: int = 252) -> dict:
    d = daily.dropna()
    if d.empty:
        return {"n_days": 0}
    full = d.reindex(pd.date_range(d.index.min(), d.index.max(), freq="1D", tz=d.index.tz), fill_value=0.0)
    full = full[full.index.dayofweek < 5]
    mu, sd = full.mean(), full.std(ddof=1)
    sharpe = mu / sd * math.sqrt(periods_per_year) if sd > 0 else 0.0
    eq = full.cumsum(); dd = (eq - eq.cummax()).min()
    years = full.groupby(full.index.year).sum()
    out = {"n_days": int(len(full)), "total": float(full.sum()), "sharpe": float(sharpe), "max_dd": float(-dd),
           "years_pos": int((years > 0).sum()), "years": int(len(years)), "yearly": {int(k): round(float(v), 2) for k, v in years.items()},
           "t": float(mu / sd * math.sqrt(len(full))) if sd > 0 else 0.0}
    if trades is not None and not trades.empty:
        r = trades.r
        out.update({"trades": int(len(r)), "mean_r": float(r.mean()), "win": float((r > 0).mean()),
                    "pf": float(r[r > 0].sum() / max(1e-9, -r[r < 0].sum())), "avg_bars": float(trades.bars.mean())})
    return out


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    h, l, c = df.mid_h, df.mid_l, df.mid_c
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


# --------------------------------------------------------- limit-entry trade mode
@njit(cache=True)
def _trade_loop_limit(bo, bh, bl, bc, ao, ah, al, ac, long_entry, short_entry, stop_dist, trail_dist,
                      time_stop_bars, slip, exit_long, exit_short, ttl, offset):
    """Same as _trade_loop but entries are limit orders: a long signal at close t places a buy limit at
    bc[t] - offset (join/below the bid); it fills at that price when al[t'] <= limit within ttl bars.
    Shorts mirror with ac[t] + offset and bh[t'] >= limit. No slippage on limit fills."""
    n = len(bo)
    t_entry = np.empty(n, np.int64); t_exit = np.empty(n, np.int64); side = np.empty(n, np.int64)
    entry_px = np.empty(n); exit_px = np.empty(n); risk = np.empty(n); reason = np.empty(n, np.int64); mfe = np.empty(n)
    k = 0; in_pos = 0; ep = 0.0; sl = 0.0; r0 = 0.0; te = 0; best = 0.0
    pending = 0; lim = 0.0; pend_stop = 0.0; pend_t = 0
    for t in range(n):
        if pending != 0:
            if t - pend_t > ttl:
                pending = 0
            elif pending > 0 and al[t] <= lim:
                ep = min(lim, ao[t]); sl = ep - pend_stop; in_pos = 1; r0 = pend_stop; te = t; best = ep; pending = 0
            elif pending < 0 and bh[t] >= lim:
                ep = max(lim, bo[t]); sl = ep + pend_stop; in_pos = -1; r0 = pend_stop; te = t; best = ep; pending = 0
        if in_pos != 0 and t > te or (in_pos != 0 and t == te and False):
            done = 0; px = 0.0
            if in_pos > 0:
                if bl[t] <= sl:
                    px = min(bo[t], sl) - slip; done = 1
                elif exit_long[t]:
                    px = bc[t] - slip; done = 3
            else:
                if ah[t] >= sl:
                    px = max(ao[t], sl) + slip; done = 1
                elif exit_short[t]:
                    px = ac[t] + slip; done = 3
            if done == 0 and time_stop_bars > 0 and (t - te) >= time_stop_bars:
                px = (bc[t] - slip) if in_pos > 0 else (ac[t] + slip); done = 2
            if done:
                t_entry[k] = te; t_exit[k] = t; side[k] = in_pos; entry_px[k] = ep; exit_px[k] = px
                risk[k] = r0; reason[k] = done; mfe[k] = (best - ep) / r0 if in_pos > 0 else (ep - best) / r0
                k += 1; in_pos = 0
            else:
                if in_pos > 0:
                    if bc[t] > best: best = bc[t]
                    if trail_dist[t] > 0:
                        cand = best - trail_dist[t]
                        if cand > sl: sl = cand
                else:
                    if ac[t] < best: best = ac[t]
                    if trail_dist[t] > 0:
                        cand = best + trail_dist[t]
                        if cand < sl: sl = cand
        elif in_pos != 0 and t == te:
            # fill bar: only check the stop against the remainder conservatively (same bar low/high)
            if in_pos > 0 and bl[t] <= sl:
                t_entry[k] = te; t_exit[k] = t; side[k] = 1; entry_px[k] = ep; exit_px[k] = sl - slip; risk[k] = r0; reason[k] = 1; mfe[k] = 0.0; k += 1; in_pos = 0
            elif in_pos < 0 and ah[t] >= sl:
                t_entry[k] = te; t_exit[k] = t; side[k] = -1; entry_px[k] = ep; exit_px[k] = sl + slip; risk[k] = r0; reason[k] = 1; mfe[k] = 0.0; k += 1; in_pos = 0
        if in_pos == 0 and pending == 0 and t < n - 1:
            if long_entry[t] and stop_dist[t] > 0:
                pending = 1; lim = bc[t] - offset; pend_stop = stop_dist[t]; pend_t = t
            elif short_entry[t] and stop_dist[t] > 0:
                pending = -1; lim = ac[t] + offset; pend_stop = stop_dist[t]; pend_t = t
    return t_entry[:k], t_exit[:k], side[:k], entry_px[:k], exit_px[:k], risk[:k], reason[:k], mfe[:k]


def trade_backtest_limit(df, long_entry, short_entry, stop_dist, trail_dist=None, time_stop_bars=0, pair="EUR_USD",
                         slip_pips=SLIP_PIPS, exit_long=None, exit_short=None, ttl=3, offset_pips=0.0):
    n = len(df); z = np.zeros(n); f = np.zeros(n, dtype=np.bool_)
    arr = lambda x: np.ascontiguousarray(np.asarray(x, dtype=float)); barr = lambda x: np.ascontiguousarray(np.asarray(x, dtype=bool))
    res = _trade_loop_limit(arr(df.bo), arr(df.bh), arr(df.bl), arr(df.bc), arr(df.ao), arr(df.ah), arr(df.al), arr(df.ac),
                            barr(long_entry), barr(short_entry), arr(np.nan_to_num(stop_dist)),
                            arr(np.nan_to_num(trail_dist)) if trail_dist is not None else z, int(time_stop_bars), slip_pips * _pip(pair),
                            barr(exit_long) if exit_long is not None else f, barr(exit_short) if exit_short is not None else f, int(ttl), offset_pips * _pip(pair))
    t_entry, t_exit, side, ep, xp, risk, reason, mfe = res
    idx = df.index
    out = pd.DataFrame({"entry_time": idx[t_entry], "exit_time": idx[t_exit], "side": side, "entry_px": ep, "exit_px": xp, "risk": risk, "reason": reason, "mfe_r": mfe})
    out["pnl"] = out.side * (out.exit_px - out.entry_px); out["r"] = out.pnl / out.risk; out["bars"] = t_exit - t_entry; out["pair"] = pair
    return out
