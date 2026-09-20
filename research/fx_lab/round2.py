"""Round 2: structural intraday/weekly effects on the DESIGN window, 7 majors, M15/H1 data.
G1 weekend_gap   Monday open (first M15 bar after Friday close) gap vs Friday close; if |gap| >= k * Friday's
                 H4 ATR, fade toward Friday close; stop = 1x gap beyond open; exit at gap fill or after 24h.
G2 nfp_drift     First Friday of month 12:30 UTC: direction of the 12:30-12:45 bar; enter at 12:45 in that
                 direction; stop = 1.0 x |move|; exit 16:00 UTC (drift hypothesis) [also FOMC 18:00 on known dates].
G3 asian_range   Range 00:00-07:00 UTC; from 07:00-11:00, breakout entry at first M15 close beyond range;
                 stop = opposite side of range (capped at 2 x H4 ATR); exit at 16:00 UTC or stop.
Run: python -m research.fx_lab.round2 [design|valid]
"""
from __future__ import annotations
import sys, json
import numpy as np
import pandas as pd
from research.fx_lab.data import bars, MAJORS
from research.fx_lab.engine import trade_backtest, atr, summarize, daily_from_trades
from research.fx_lab.protocol import window, clip_trades, DESIGN, VALID, OUT, table

FOMC = ["2015-01-28","2015-03-18","2015-04-29","2015-06-17","2015-07-29","2015-09-17","2015-10-28","2015-12-16",
        "2016-01-27","2016-03-16","2016-04-27","2016-06-15","2016-07-27","2016-09-21","2016-11-02","2016-12-14",
        "2017-02-01","2017-03-15","2017-05-03","2017-06-14","2017-07-26","2017-09-20","2017-11-01","2017-12-13",
        "2018-01-31","2018-03-21","2018-05-02","2018-06-13","2018-08-01","2018-09-26","2018-11-08","2018-12-19",
        "2019-01-30","2019-03-20","2019-05-01","2019-06-19","2019-07-31","2019-09-18","2019-10-30","2019-12-11",
        "2020-01-29","2020-03-03","2020-03-15","2020-04-29","2020-06-10","2020-07-29","2020-09-16","2020-11-05","2020-12-16",
        "2021-01-27","2021-03-17","2021-04-28","2021-06-16","2021-07-28","2021-09-22","2021-11-03","2021-12-15",
        "2022-01-26","2022-03-16","2022-05-04","2022-06-15","2022-07-27","2022-09-21","2022-11-02","2022-12-14",
        "2023-02-01","2023-03-22","2023-05-03","2023-06-14","2023-07-26","2023-09-20","2023-11-01","2023-12-13",
        "2024-01-31","2024-03-20","2024-05-01","2024-06-12","2024-07-31","2024-09-18","2024-11-07","2024-12-18",
        "2025-01-29","2025-03-19","2025-05-07","2025-06-18","2025-07-30","2025-09-17","2025-10-29","2025-12-10",
        "2026-01-28","2026-03-18","2026-04-29","2026-06-17","2026-07-29"]


def _h4_atr_on_m15(df):
    h4 = bars_h4_cache[df.attrs["pair"]]
    a = atr(h4, 14)
    return a.reindex(df.index, method="ffill")


bars_h4_cache = {}


def _prep(pair, w):
    df = window(bars(pair, "M15"), w, 400)
    df.attrs["pair"] = pair
    bars_h4_cache[pair] = bars(pair, "H4")
    return df


def weekend_gap(df, pair, k=0.5, hold_bars=96):
    idx = df.index
    is_first = (idx.dayofweek == 6) | ((idx.dayofweek == 0) & (idx.hour < 1))   # Sunday 21/22:00 UTC open
    first_of_week = pd.Series(is_first, index=idx) & ~pd.Series(is_first, index=idx).shift(1, fill_value=False)
    prev_close = df.mid_c.shift(1)
    gap = df.mid_o - prev_close
    a = _h4_atr_on_m15(df)
    n = len(df)
    le = ((first_of_week) & (gap <= -k * a)).values   # gapped down -> fade long
    se = ((first_of_week) & (gap >= k * a)).values
    stop = (gap.abs()).clip(lower=a * 0.5).values
    # exit at fill: for longs, when mid_h >= prev_close ; implement as exit flags at bar close if fill touched
    fill_long = (df.mid_h >= prev_close.where(first_of_week).ffill()).values
    fill_short = (df.mid_l <= prev_close.where(first_of_week).ffill()).values
    return trade_backtest(df, le, se, stop, None, time_stop_bars=hold_bars, pair=pair, exit_long=fill_long, exit_short=fill_short)


def nfp_drift(df, pair, hold_to_hour=16, include_fomc=True):
    idx = df.index
    first_fri = (idx.dayofweek == 4) & (idx.day <= 7)
    nfp_bar = first_fri & (idx.hour == 12) & (idx.minute == 30)
    ev = pd.Series(nfp_bar, index=idx)
    if include_fomc:
        dates = set(pd.to_datetime(FOMC).date)
        fomc_bar = pd.Series([(d.date() in dates) and d.hour == 18 and d.minute == 0 for d in idx], index=idx)
        ev = ev | fomc_bar
    move = df.mid_c - df.mid_o
    a = _h4_atr_on_m15(df)
    big = move.abs() >= 0.3 * a
    le, se = (ev & (move > 0) & big).values, (ev & (move < 0) & big).values
    stop = move.abs().clip(lower=0.3 * a).values
    exit_flag = ((idx.hour >= hold_to_hour) & (idx.minute == 0)) | ((idx.hour == 20) & (idx.minute == 0))
    return trade_backtest(df, le, se, stop, None, time_stop_bars=40, pair=pair, exit_long=exit_flag, exit_short=exit_flag)


def asian_range(df, pair, start=0, end=7, entry_until=11, exit_hour=16, min_range_atr=0.3):
    idx = df.index
    day = (idx - pd.Timedelta(hours=start)).floor("1D")
    in_range = (idx.hour >= start) & (idx.hour < end)
    hi = df.mid_h.where(in_range).groupby(day).cummax().ffill()
    lo = df.mid_l.where(in_range).groupby(day).cummin().ffill()
    # freeze range after `end`
    rng_hi = hi.where(idx.hour >= end).groupby(day).transform("first")
    rng_lo = lo.where(idx.hour >= end).groupby(day).transform("first")
    a = _h4_atr_on_m15(df)
    win_ = (idx.hour >= end) & (idx.hour < entry_until) & (idx.dayofweek < 5)
    rng = (rng_hi - rng_lo)
    ok = (rng >= min_range_atr * a) & (rng <= 2.0 * a)
    le = (win_ & ok & (df.mid_c > rng_hi)).values
    se = (win_ & ok & (df.mid_c < rng_lo)).values
    stop = rng.clip(upper=2.0 * a).values
    exit_flag = ((idx.hour >= exit_hour) & (idx.minute == 0))
    return trade_backtest(df, le, se, stop, None, time_stop_bars=60, pair=pair, exit_long=exit_flag, exit_short=exit_flag)


FAMILIES = {"weekend_gap": weekend_gap, "nfp_drift": nfp_drift, "asian_range": asian_range}


def run(fn, w, **params):
    per_pair, dailies, alltr = {}, [], []
    for pair in MAJORS:
        df = _prep(pair, w)
        tr = clip_trades(fn(df, pair, **params), w)
        d = daily_from_trades(tr); per_pair[pair] = summarize(d, tr); dailies.append(d.rename(pair)); alltr.append(tr)
    D = pd.concat(dailies, axis=1).fillna(0.0); port = D.sum(axis=1) / len(MAJORS)
    trades = pd.concat(alltr, ignore_index=True)
    return {"portfolio": summarize(port, trades), "per_pair": per_pair, "daily": port, "trades": trades}


if __name__ == "__main__":
    w = VALID if (len(sys.argv) > 1 and sys.argv[1] == "valid") else DESIGN
    for name, fn in FAMILIES.items():
        res = run(fn, w)
        print(table(res, f"{name} {w}"), flush=True)
        if name == "asian_range":
            # one-day-per-pair dedupe: trades per day
            print("   trades/pair/year:", round(res['portfolio']['trades'] / 7 / 6, 1))
