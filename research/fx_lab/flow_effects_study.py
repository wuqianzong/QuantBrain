"""Three published, flow-driven FX effects, tested at OANDA retail costs.

Pre-registered before any run (2026-10-01). Each hypothesis comes from the
literature with a stated economic mechanism; nothing here was tuned on data.

H-A  Month-end equity-hedge rebalancing (Melvin & Prins 2015, JIMF).
     Funds that hedge foreign equity holdings resize hedges at the London 4pm
     fix on the last trading day of the month. If US equities outperformed a
     foreign market month-to-date, the USD is sold into the fix.
     Pairs and indices: EUR_USD/EU50_EUR, GBP_USD/UK100_GBP, AUD_USD/AU200_AUD,
     USD_JPY/JP225_USD, USD_CHF/CH20_CHF; US = SPX500_USD.
     Event: the last weekday of each month. rel = US month-to-date return minus
     foreign month-to-date return (H1 closes: last close of the previous month
     to the last close before entry). Position against the USD when rel > 0,
     with the USD when rel < 0. Entry 08:00 London, exit 16:00 London (the fix
     bar's open).

H-B  FOMC-day dollar premium (Mueller, Tahbaz-Salehi & Vedolin 2017, JF).
     Short USD against EUR, GBP, AUD, NZD, CAD, CHF and JPY, equal weight, on
     scheduled FOMC statement days. Window: 15:45 New York time on the
     previous business day to 15:45 New York time on the statement day (after
     the statement and the press conference, before the 17:00 NY rollover).
     Control: the same window on all other weekdays.

H-C  Gotobi-day Tokyo fix (Ito & Yamada 2017). Importers' dollar demand at the
     09:55 JST fix on settlement days pushes USD/JPY up into the fix. Event: the
     5th, 10th, 15th, 20th, 25th and last calendar day of each month, moved to
     the previous weekday when it falls on a weekend (Japanese public holidays
     are not modelled; on those days no fix happens, which only dilutes the
     test). Buy USD/JPY at 08:00 JST, sell at 09:55 JST. Control: the same
     window on non-gotobi weekdays.

Execution: buy at the ask, sell at the bid, bar opens, plus 0.1 pip slippage
per side; results in basis points of price, net. Per event, H-A and H-B average
their pairs into one portfolio return.

Periods: PRIMARY 2015-01-01 to 2026-09-04 (after or around publication, the
period that matters for trading now); REPLICATION 2005-01-01 to 2014-12-31.
Pass: primary mean net > 0 with t > 2 over events, AND replication mean net > 0.
With three hypotheses, t > 2.4 (Bonferroni at 5%) is reported as the strict bar.

Run: python -m research.fx_lab.flow_effects_study
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.data import CACHE, PIP

ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "artifacts" / "oanda_history"
OUT = ROOT / "artifacts" / "fx_lab" / "flow_effects_20261001"
PRIMARY = ("2015-01-01", "2026-09-05")
REPLICATION = ("2005-01-01", "2015-01-01")
SLIP_PIPS = 0.1
HEDGE_PAIRS = {"EUR_USD": "EU50_EUR", "GBP_USD": "UK100_GBP", "AUD_USD": "AU200_AUD",
               "USD_JPY": "JP225_USD", "USD_CHF": "CH20_CHF"}
FOMC_PAIRS = ("EUR_USD", "GBP_USD", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF", "USD_JPY")
# Scheduled FOMC statement days, from federalreserve.gov (fomccalendars.htm and
# fomchistoricalYYYY.htm), verified 2026-10-01. 2020-03-18 was cancelled
# (replaced by the unscheduled 2020-03-15 action) and is excluded.
FOMC = """
2005-02-02 2005-03-22 2005-05-03 2005-06-30 2005-08-09 2005-09-20 2005-11-01 2005-12-13
2006-01-31 2006-03-28 2006-05-10 2006-06-29 2006-08-08 2006-09-20 2006-10-25 2006-12-12
2007-01-31 2007-03-21 2007-05-09 2007-06-28 2007-08-07 2007-09-18 2007-10-31 2007-12-11
2008-01-30 2008-03-18 2008-04-30 2008-06-25 2008-08-05 2008-09-16 2008-10-29 2008-12-16
2009-01-28 2009-03-18 2009-04-29 2009-06-24 2009-08-12 2009-09-23 2009-11-04 2009-12-16
2010-01-27 2010-03-16 2010-04-28 2010-06-23 2010-08-10 2010-09-21 2010-11-03 2010-12-14
2011-01-26 2011-03-15 2011-04-27 2011-06-22 2011-08-09 2011-09-21 2011-11-02 2011-12-13
2012-01-25 2012-03-13 2012-04-25 2012-06-20 2012-08-01 2012-09-13 2012-10-24 2012-12-12
2013-01-30 2013-03-20 2013-05-01 2013-06-19 2013-07-31 2013-09-18 2013-10-30 2013-12-18
2014-01-29 2014-03-19 2014-04-30 2014-06-18 2014-07-30 2014-09-17 2014-10-29 2014-12-17
2015-01-28 2015-03-18 2015-04-29 2015-06-17 2015-07-29 2015-09-17 2015-10-28 2015-12-16
2016-01-27 2016-03-16 2016-04-27 2016-06-15 2016-07-27 2016-09-21 2016-11-02 2016-12-14
2017-02-01 2017-03-15 2017-05-03 2017-06-14 2017-07-26 2017-09-20 2017-11-01 2017-12-13
2018-01-31 2018-03-21 2018-05-02 2018-06-13 2018-08-01 2018-09-26 2018-11-08 2018-12-19
2019-01-30 2019-03-20 2019-05-01 2019-06-19 2019-07-31 2019-09-18 2019-10-30 2019-12-11
2020-01-29 2020-04-29 2020-06-10 2020-07-29 2020-09-16 2020-11-05 2020-12-16
2021-01-27 2021-03-17 2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15
2022-01-26 2022-03-16 2022-05-04 2022-06-15 2022-07-27 2022-09-21 2022-11-02 2022-12-14
2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 2023-11-01 2023-12-13
2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18
2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10
2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29
""".split()


def _read_ba(folder: Path, granularity: str) -> pd.DataFrame:
    b = pd.read_csv(folder / f"{granularity}_bid.csv.gz", usecols=["time", "open", "close"])
    a = pd.read_csv(folder / f"{granularity}_ask.csv.gz", usecols=["time", "open", "close"])
    m = b.merge(a, on="time", suffixes=("_b", "_a"))
    m["time"] = pd.to_datetime(m.time, utc=True)
    return pd.DataFrame({"bo": m.open_b.values, "ao": m.open_a.values, "bc": m.close_b.values, "ac": m.close_a.values},
                        index=m.time).sort_index()


def fx_m15(pair: str) -> pd.DataFrame:
    recent = pd.read_pickle(CACHE / f"{pair}_M15.pkl")[["bo", "ao", "bc", "ac"]]
    old = _read_ba(HISTORY / f"{pair.lower()}_m15_2005_2014", "m15")
    frame = pd.concat([old[old.index < recent.index[0]], recent])
    return frame[~frame.index.duplicated()].sort_index()


def usdjpy_m5() -> pd.DataFrame:
    old = _read_ba(HISTORY / "usd_jpy_m5_2005_2014", "m5")
    recent = _read_ba(ROOT / "artifacts/oanda_rule_based_oos/usdjpy/raw", "m5")
    frame = pd.concat([old[old.index < recent.index[0]], recent])
    return frame[~frame.index.duplicated()].sort_index()


def index_close(instrument: str) -> pd.Series:
    folder = HISTORY / f"{instrument.lower()}_h1_2004_2026"
    b = pd.read_csv(folder / "h1_bid.csv.gz", usecols=["time", "close"])
    a = pd.read_csv(folder / "h1_ask.csv.gz", usecols=["time", "close"])
    m = b.merge(a, on="time", suffixes=("_b", "_a"))
    # Indexed by the bar's END time, so ``asof(t)`` is the last close known at t.
    return pd.Series(((m.close_b + m.close_a) / 2).values,
                     index=pd.to_datetime(m.time, utc=True) + pd.Timedelta(hours=1)).sort_index()


def trade(frame: pd.DataFrame, pair: str, entry: pd.Timestamp, exit_: pd.Timestamp, side: int) -> dict | None:
    """Open-price fills at the bars starting at ``entry`` and ``exit_``; None if either bar is missing."""
    if entry not in frame.index or exit_ not in frame.index:
        return None
    slip = SLIP_PIPS * PIP[pair]
    e, x = frame.loc[entry], frame.loc[exit_]
    if side > 0:
        fill_in, fill_out = e.ao + slip, x.bo - slip
    else:
        fill_in, fill_out = e.bo - slip, x.ao + slip
    mid_in, mid_out = (e.ao + e.bo) / 2, (x.ao + x.bo) / 2
    return {"net_bps": side * (fill_out - fill_in) / mid_in * 1e4,
            "gross_bps": side * (mid_out - mid_in) / mid_in * 1e4}


def local(day: pd.Timestamp, hhmm: str, tz: str) -> pd.Timestamp:
    return pd.Timestamp(f"{day.date()} {hhmm}", tz=tz).tz_convert("UTC")


def month_end_hedge() -> pd.DataFrame:
    frames = {pair: fx_m15(pair) for pair in HEDGE_PAIRS}
    closes = {name: index_close(name) for name in (*HEDGE_PAIRS.values(), "SPX500_USD")}
    days = pd.bdate_range("2005-01-01", "2026-09-04", tz="UTC")
    last_days = pd.Series(days).groupby([days.year, days.month]).max().tolist()
    rows = []
    for day in last_days:
        entry, exit_ = local(day, "08:00", "Europe/London"), local(day, "16:00", "Europe/London")
        month_start = pd.Timestamp(day.year, day.month, 1, tz="UTC")
        us = closes["SPX500_USD"]
        us_ret = us.asof(entry) / us.asof(month_start) - 1
        for pair, index in HEDGE_PAIRS.items():
            foreign = closes[index]
            if pd.isna(foreign.asof(month_start)) or pd.isna(us_ret):
                continue
            rel = us_ret - (foreign.asof(entry) / foreign.asof(month_start) - 1)
            usd_sold = 1 if rel > 0 else -1
            side = usd_sold if pair.endswith("_USD") else -usd_sold
            result = trade(frames[pair], pair, entry, exit_, side)
            if result:
                rows.append({"event": day.date(), "pair": pair, "rel_pct": rel * 100, "side": side, **result})
    return pd.DataFrame(rows)


def fomc_day() -> pd.DataFrame:
    frames = {pair: fx_m15(pair) for pair in FOMC_PAIRS}
    fomc_days = {pd.Timestamp(d).date() for d in FOMC}
    rows = []
    for day in pd.bdate_range("2005-01-04", "2026-09-04"):
        previous = day - pd.offsets.BDay(1)
        entry, exit_ = local(previous, "15:45", "America/New_York"), local(day, "15:45", "America/New_York")
        is_fomc = day.date() in fomc_days
        for pair in FOMC_PAIRS:
            side = 1 if pair.endswith("_USD") else -1  # short USD
            result = trade(frames[pair], pair, entry, exit_, side)
            if result:
                rows.append({"event": day.date(), "fomc": is_fomc, "pair": pair, **result})
    return pd.DataFrame(rows)


def gotobi_days(start: str, end: str) -> set:
    out = set()
    for month in pd.period_range(start, end, freq="M"):
        last = month.days_in_month
        for d in (5, 10, 15, 20, 25, last):
            day = pd.Timestamp(month.year, month.month, min(d, last))
            while day.weekday() >= 5:
                day -= pd.Timedelta(days=1)
            out.add(day.date())
    return out


def gotobi() -> pd.DataFrame:
    frame = usdjpy_m5()
    goto = gotobi_days("2005-01", "2026-09")
    rows = []
    for day in pd.bdate_range("2005-01-03", "2026-09-04"):
        entry, exit_ = local(day, "08:00", "Asia/Tokyo"), local(day, "09:55", "Asia/Tokyo")
        result = trade(frame, "USD_JPY", entry, exit_, 1)
        if result:
            rows.append({"event": day.date(), "gotobi": day.date() in goto, "pair": "USD_JPY", **result})
    return pd.DataFrame(rows)


def summarise(per_event: pd.Series) -> dict:
    x = per_event.to_numpy()
    sd = x.std(ddof=1) if len(x) > 1 else 0.0
    return {"events": len(x), "mean_bps": round(float(x.mean()), 2) if len(x) else None,
            "t": round(float(x.mean() / sd * math.sqrt(len(x))), 2) if sd > 0 else 0.0,
            "hit_rate": round(float((x > 0).mean()), 3) if len(x) else None}


def periods(frame: pd.DataFrame, value: str) -> dict:
    per_event = frame.groupby("event")[value].mean()
    when = pd.to_datetime(pd.Series(per_event.index))
    out = {}
    for name, (start, end) in (("primary", PRIMARY), ("replication", REPLICATION)):
        mask = ((when >= start) & (when < end)).to_numpy()
        out[name] = summarise(per_event[mask])
    return out


def verdict(result: dict) -> dict:
    p, r = result["net"]["primary"], result["net"]["replication"]
    return {"pass": bool(p["mean_bps"] > 0 and p["t"] > 2 and r["mean_bps"] > 0),
            "strict_pass": bool(p["mean_bps"] > 0 and p["t"] > 2.4 and r["mean_bps"] > 0)}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    report = {}

    hedge = month_end_hedge()
    hedge.to_csv(OUT / "month_end_hedge.csv", index=False)
    report["H-A month-end hedge"] = {"net": periods(hedge, "net_bps"), "gross": periods(hedge, "gross_bps"),
                                     "by_pair_primary_net_bps": hedge[pd.to_datetime(hedge.event) >= PRIMARY[0]]
                                     .groupby("pair").net_bps.mean().round(2).to_dict()}
    report["H-A month-end hedge"]["verdict"] = verdict(report["H-A month-end hedge"])

    fomc = fomc_day()
    fomc.to_csv(OUT / "fomc_day.csv.gz", index=False, compression="gzip")
    on, off = fomc[fomc.fomc], fomc[~fomc.fomc]
    report["H-B FOMC day"] = {"net": periods(on, "net_bps"), "gross": periods(on, "gross_bps"),
                              "control_non_fomc_net": periods(off, "net_bps"),
                              "by_pair_primary_net_bps": on[pd.to_datetime(on.event) >= PRIMARY[0]]
                              .groupby("pair").net_bps.mean().round(2).to_dict()}
    report["H-B FOMC day"]["verdict"] = verdict(report["H-B FOMC day"])

    goto = gotobi()
    goto.to_csv(OUT / "gotobi.csv.gz", index=False, compression="gzip")
    g_on, g_off = goto[goto.gotobi], goto[~goto.gotobi]
    report["H-C gotobi"] = {"net": periods(g_on, "net_bps"), "gross": periods(g_on, "gross_bps"),
                            "control_non_gotobi_net": periods(g_off, "net_bps"),
                            "control_non_gotobi_gross": periods(g_off, "gross_bps")}
    report["H-C gotobi"]["verdict"] = verdict(report["H-C gotobi"])

    (OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
