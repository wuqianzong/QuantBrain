"""Follow-up on the two flow effects that showed a gross edge (2026-10-01).

Declared after reading flow_effects_study results and before running this file.

FOMC day (H-B):
* Add overnight financing. The window crosses one 17:00 New York rollover
  (three nights when that rollover is a Wednesday). Short USD against a
  currency earns (r_ccy - r_usd) per night minus an 0.8%/yr markup
  (research/fx_lab/rates.py, approximate policy rates).
* Robustness (information only): median, 5% trimmed mean, excluding 2008,
  per-year means.
* H-B2, taken from the paper's own heterogeneity result rather than from our
  data: each event, short USD only against the three currencies with the
  highest policy-rate differential versus the USD at that time. Same pass rule
  as H-B: 2015-2026 mean net > 0 with t > 2, and 2005-2014 mean net > 0.

Gotobi (H-C):
* Descriptive: the mean mid-price path of USD/JPY from 07:00 JST on gotobi
  and non-gotobi weekdays, and the median spread by time of day.
* Entry-time selection on 2005-2014 ONLY: entry in {07:00, 07:30, 08:00,
  08:30, 09:00, 09:15, 09:30} JST, exit 09:55 JST. The entry with the highest
  2005-2014 net mean is confirmed once on 2015-2026: pass if net mean > 0 with
  t > 2. (The 08:00 entry was already seen on both periods; if it is selected,
  the confirmation is not independent and is reported as such.)

Run: python -m research.fx_lab.flow_effects_followup
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.flow_effects_study import (
    FOMC, FOMC_PAIRS, OUT, PRIMARY, REPLICATION, fx_m15, gotobi_days, local, summarise, trade, usdjpy_m5,
)
from research.fx_lab.rates import rate_series

MARKUP = 0.8  # percent per year, per side, OANDA-implied
ENTRIES_JST = ("07:00", "07:30", "08:00", "08:30", "09:00", "09:15", "09:30")


def split(per_event: pd.Series) -> dict:
    when = pd.to_datetime(pd.Series(per_event.index))
    return {name: summarise(per_event[((when >= s) & (when < e)).to_numpy()])
            for name, (s, e) in (("primary", PRIMARY), ("replication", REPLICATION))}


def fomc_followup() -> dict:
    frames = {pair: fx_m15(pair) for pair in FOMC_PAIRS}
    days = [pd.Timestamp(d) for d in FOMC]
    rates = rate_series(pd.DatetimeIndex(days))
    rows = []
    for day in days:
        previous = day - pd.offsets.BDay(1)
        entry, exit_ = local(previous, "15:45", "America/New_York"), local(day, "15:45", "America/New_York")
        nights = 3 if previous.weekday() == 2 else 1  # rollover crossed is on the entry day
        for pair in FOMC_PAIRS:
            ccy = pair.replace("USD", "").strip("_")
            side = 1 if pair.endswith("_USD") else -1
            result = trade(frames[pair], pair, entry, exit_, side)
            if not result:
                continue
            diff = float(rates.loc[day, ccy] - rates.loc[day, "USD"])
            financing = (diff - MARKUP) / 365 * nights * 100  # bps
            rows.append({"event": day.date(), "pair": pair, "rate_diff": diff,
                         "net_bps": result["net_bps"] + financing, "gross_bps": result["gross_bps"],
                         "financing_bps": financing})
    frame = pd.DataFrame(rows)
    frame.to_csv(OUT / "fomc_followup.csv", index=False)
    per_event = frame.groupby("event").net_bps.mean()
    frame["rank"] = frame.groupby("event").rate_diff.rank(ascending=False, method="first")
    top3 = frame[frame["rank"] <= 3].groupby("event").net_bps.mean()
    years = pd.to_datetime(pd.Series(per_event.index)).dt.year.to_numpy()
    x = per_event.to_numpy()
    trimmed = np.sort(x)[int(0.05 * len(x)): len(x) - int(0.05 * len(x))]
    return {
        "H-B with financing": split(per_event),
        "mean financing bps per event": round(float(frame.groupby("event").financing_bps.mean().mean()), 2),
        "H-B2 top-3 rate differential": split(top3),
        "H-B2 verdict": {"pass": bool(split(top3)["primary"]["mean_bps"] > 0 and split(top3)["primary"]["t"] > 2
                                      and split(top3)["replication"]["mean_bps"] > 0)},
        "robustness_all_years": {"median_bps": round(float(np.median(x)), 2), "trimmed5_mean_bps": round(float(trimmed.mean()), 2),
                                 "ex_2008_mean_bps": round(float(x[years != 2008].mean()), 2),
                                 "all_events": summarise(per_event)},
        "per_year_mean_bps": pd.Series(x).groupby(years).mean().round(1).to_dict(),
    }


def gotobi_followup() -> dict:
    frame = usdjpy_m5()
    goto = gotobi_days("2005-01", "2026-09")
    mid = (frame.ao + frame.bo) / 2
    spread_bps = (frame.ao - frame.bo) / mid * 1e4
    grid = pd.date_range("07:00", "11:00", freq="5min").strftime("%H:%M")
    paths = {True: [], False: []}
    spreads = []
    rows = []
    for day in pd.bdate_range("2005-01-03", "2026-09-04"):
        is_goto = day.date() in goto
        stamps = [local(day, t, "Asia/Tokyo") for t in grid]
        if stamps[0] in mid.index:
            base = mid.loc[stamps[0]]
            path = [(mid.loc[s] / base - 1) * 1e4 if s in mid.index else np.nan for s in stamps]
            paths[is_goto].append((day, path))
            spreads.append([spread_bps.loc[s] if s in spread_bps.index else np.nan for s in stamps])
        for entry_t in ENTRIES_JST:
            result = trade(frame, "USD_JPY", local(day, entry_t, "Asia/Tokyo"), local(day, "09:55", "Asia/Tokyo"), 1)
            if result:
                rows.append({"event": day.date(), "gotobi": is_goto, "entry_jst": entry_t, **result})
    trades = pd.DataFrame(rows)
    trades.to_csv(OUT / "gotobi_followup.csv.gz", index=False, compression="gzip")
    profile = {}
    for label, is_goto in (("gotobi", True), ("other", False)):
        for period, (s, e) in (("primary", PRIMARY), ("replication", REPLICATION)):
            chosen = [p for d, p in paths[is_goto] if pd.Timestamp(s) <= d < pd.Timestamp(e)]
            mean_path = np.nanmean(np.array(chosen), axis=0)
            profile[f"{label}_{period}"] = {t: round(float(v), 2) for t, v in zip(grid, mean_path) if t[-2:] in ("00", "30") or t in ("09:15", "09:55")}
    median_spread = {t: round(float(v), 2) for t, v in zip(grid, np.nanmedian(np.array(spreads), axis=0)) if t[-2:] in ("00", "30") or t in ("09:15", "09:55")}
    by_entry = {}
    g = trades[trades.gotobi]
    for entry_t in ENTRIES_JST:
        per_event = g[g.entry_jst == entry_t].set_index("event").net_bps
        gross = g[g.entry_jst == entry_t].set_index("event").gross_bps
        by_entry[entry_t] = {"net": split(per_event), "gross": split(gross)}
    selected = max(ENTRIES_JST, key=lambda t: by_entry[t]["net"]["replication"]["mean_bps"])
    confirm = by_entry[selected]["net"]["primary"]
    return {"mean_path_bps_from_0700_jst": profile, "median_spread_bps_by_jst": median_spread,
            "by_entry_gotobi": by_entry, "selected_on_2005_2014": selected,
            "confirmation_2015_2026": confirm,
            "pass": bool(confirm["mean_bps"] > 0 and confirm["t"] > 2),
            "independent_confirmation": selected != "08:00"}


def main() -> None:
    report = {"FOMC": fomc_followup(), "gotobi": gotobi_followup()}
    (OUT / "followup_report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
