"""US macro surprises (NFP, unemployment, CPI, ...) and P1/P2 outcomes.

The Forex Factory cache records each event's local (Asia/Tehran) date at
midnight. US releases at 12:30-19:00 UTC fall on the same Tehran calendar date,
so the date part is used for day-level alignment. Cache coverage ends 2025-04.

Surprise = actual - forecast, parsed per indicator, then z-scored with an
expanding mean/std (causal). Composite USD-strength surprise:
    z(NFP) + z(CPI) - z(unemployment)
Positive means data pointed to USD strength (EUR/USD down).

Tests
    release-day vs non-release-day outcomes
    outcome by surprise sign, per profile
    the economically aligned hypothesis:
        P1 (long EUR/USD) better when USD-strength surprise is negative
        P2 (short EUR/USD) better when USD-strength surprise is positive

Run:
    python3 -m research.oanda_rule_based.us_macro_study
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT

OUT = ROOT / "artifacts/oanda_rule_based/us_macro"
LEDGER = ROOT / "artifacts/oanda_rule_based/di_session/baseline.csv.gz"
CAL = ROOT / "artifacts/external/ff_calendar/forex_factory_cache.csv"
WINDOWS = {"discovery": ("2015-04-01", "2021-01-01"),
           "validation": ("2021-01-01", "2024-01-01"),
           "untouched": ("2024-01-01", "2025-04-01")}
EVENTS = {
    "Non-Farm Employment Change": "nfp",
    "Unemployment Rate": "unemp",
    "CPI m/m": "cpi",
    "Core CPI m/m": "core_cpi",
    "Average Hourly Earnings m/m": "ahe",
    "Retail Sales m/m": "retail",
    "ISM Manufacturing PMI": "ism",
}


def parse_value(s):
    if not isinstance(s, str):
        return np.nan
    t = s.strip().replace(",", "")
    if t in ("", "-", "—"):
        return np.nan
    mult = 1.0
    if t.endswith("K"):
        mult, t = 1e3, t[:-1]
    elif t.endswith("M"):
        mult, t = 1e6, t[:-1]
    elif t.endswith("B"):
        mult, t = 1e9, t[:-1]
    t = t.replace("%", "")
    try:
        return float(t) * mult
    except ValueError:
        return np.nan


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    d = pd.read_csv(CAL, usecols=["DateTime", "Currency", "Impact", "Event", "Actual", "Forecast"])
    d["event_date"] = pd.to_datetime(d["DateTime"].str[:10], errors="coerce")
    us = d[(d.Currency == "USD") & (d.Event.isin(EVENTS))].dropna(subset=["event_date"]).copy()
    us["actual"] = us.Actual.map(parse_value)
    us["forecast"] = us.Forecast.map(parse_value)
    us = us.dropna(subset=["actual", "forecast"])
    us["surprise"] = us.actual - us.forecast
    us["tag"] = us.Event.map(EVENTS)
    # expanding z per indicator (causal)
    us = us.sort_values("event_date")
    for tag, g in us.groupby("tag"):
        hist = []
        zs = []
        for s in g.surprise:
            if len(hist) >= 24 and np.std(hist, ddof=1) > 0:
                zs.append((s - np.mean(hist)) / np.std(hist, ddof=1))
            else:
                zs.append(np.nan)
            hist.append(s)
        us.loc[g.index, "z"] = zs
    us["surprise_sign"] = np.sign(us.surprise)
    us.to_csv(OUT / "events.csv", index=False)
    print(f"parsed {len(us)} events of {EVENTS}")
    print(us.groupby("tag").agg(n=("z", "size"), first=("event_date", "min"), last=("event_date", "max")).to_string())

    led = pd.read_csv(LEDGER, parse_dates=["entry_time"])
    led["entry_time"] = pd.to_datetime(led["entry_time"], utc=True)
    led["date"] = led.entry_time.dt.tz_convert("UTC").dt.tz_localize(None).dt.normalize()

    # most recent event per trade within 5 calendar days
    by_date = us[["event_date", "tag", "z", "surprise_sign"]].sort_values("event_date")
    def attach(row):
        past = by_date[by_date.event_date <= row.date]
        if past.empty:
            return pd.Series({"tag": None, "z": np.nan, "days": np.nan})
        last_date = past.event_date.max()
        if (row.date - last_date).days > 5:
            return pd.Series({"tag": None, "z": np.nan, "days": (row.date - last_date).days})
        last = past[past.event_date == last_date].iloc[-1]
        return pd.Series({"tag": last.tag, "z": last.z, "days": (row.date - last_date).days})
    led = pd.concat([led, led.apply(attach, axis=1)], axis=1)

    # composite USD-strength surprise: NFP + CPI - unemployment, from the latest z of each
    piv = us.pivot_table(index="event_date", columns="tag", values="z", aggfunc="last").sort_index()
    piv = piv.ffill(limit=5)
    def composite(row):
        past = piv[piv.index <= row.date]
        if past.empty:
            return np.nan
        last = past.iloc[-1]
        vals = [last.get("nfp", np.nan), last.get("cpi", np.nan), -last.get("unemp", np.nan)]
        vals = [v for v in vals if np.isfinite(v)]
        return float(np.mean(vals)) if vals else np.nan
    led["usd_surprise"] = led.apply(composite, axis=1)

    print("\n=== release-day proximity (any key event within 5 days) ===")
    led["near"] = led.z.notna()
    print(led.groupby(["profile", "near"]).net_r.agg(["size", "mean"]).round(3).to_string())

    print("\n=== outcome by latest surprise sign, per profile ===")
    led["sign_group"] = np.where(led.z > 0.5, "positive", np.where(led.z < -0.5, "negative", "neutral"))
    print(led.groupby(["profile", "sign_group"]).net_r.agg(["size", "mean"]).round(3).to_string())

    print("\n=== economically aligned: P1 vs USD-strength surprise ===")
    if led.usd_surprise.notna().sum() > 60:
        led["usd_group"] = np.where(led.usd_surprise > 0.25, "usd_strong", np.where(led.usd_surprise < -0.25, "usd_weak", "neutral"))
        print(led.groupby(["profile", "usd_group"]).net_r.agg(["size", "mean"]).round(3).to_string())
        print("\nper window, P1 usd_weak vs usd_strong and P2 the reverse:")
        for prof, want in ((1, "usd_weak"), (2, "usd_strong")):
            line = []
            for w, (s, e) in WINDOWS.items():
                g = led[(led.profile == prof) & (led.date >= s) & (led.date < e)]
                fav = g[g.usd_group == want].net_r
                opp = g[g.usd_group == ("usd_strong" if want == "usd_weak" else "usd_weak")].net_r
                line.append(f"{w} fav {fav.mean():+.2f}(n={len(fav)}) vs opp {opp.mean():+.2f}(n={len(opp)})")
            print(f"  P{prof}: " + " | ".join(line))

    led.to_csv(OUT / "trade_macro.csv.gz", index=False)
    (OUT / "summary.json").write_text(json.dumps({"events": int(len(us))}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
