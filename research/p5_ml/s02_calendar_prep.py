"""s02 calendar preparation: repair and parse the Forex Factory calendar archive. Uses no prices.

Source: huggingface.co/datasets/Ehsanrs2/Forex_Factory_Calendar (MIT), saved to
artifacts/external/ff_calendar/forex_factory_cache.csv. Timestamps are Tehran wall clock with an offset.

Repairs (found in s02, see spec/s02_data.md):
1. Rows at 00:00:00 local share the time slot of the row above (the site leaves the time cell blank);
   the scraper wrote midnight. Their time is carried forward from the previous timed row of the same
   local date. A 00:00 row with no earlier timed row that day keeps time_quality = "date_only".
2. Iran abolished daylight saving after 2022-09-21, but summer rows after that are labelled +04:30.
   From 2022-09-22 the wall clock is read as +03:30.
Rows at 23:59:59 are all-day items (holidays, tentative): time_quality = "all_day".

Validation (no price data): official release times of anchor events in their home time zone.

Run:  python -m research.p5_ml.s02_calendar_prep
"""

from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd

from research.p5_ml.s01_replication import ART, sha

SRC = ART / "external/ff_calendar/forex_factory_cache.csv"
OUT = ART / "p5_ml/s02_data"
IRAN_NO_DST = pd.Timestamp("2022-09-22")
MULT = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}
HOME_TZ = {"USD": "America/New_York", "EUR": "Europe/Berlin", "GBP": "Europe/London", "CAD": "America/Toronto",
           "JPY": "Asia/Tokyo", "AUD": "Australia/Sydney", "NZD": "Pacific/Auckland", "CHF": "Europe/Zurich",
           "CNY": "Asia/Shanghai"}
# official release times (public in advance) for scheduled releases the archive lost the time of
OFFICIAL = {
    **{("USD", e): ("America/New_York", "08:30") for e in (
        "Unemployment Rate", "Retail Sales m/m", "Core Retail Sales m/m", "CPI y/y", "CPI m/m", "Core CPI m/m",
        "Philly Fed Manufacturing Index", "Trade Balance", "Employment Cost Index q/q", "Personal Spending m/m",
        "Core PCE Price Index m/m", "PPI m/m", "Core PPI m/m", "Average Hourly Earnings m/m", "Advance GDP q/q",
        "Prelim GDP q/q", "Final GDP q/q", "Durable Goods Orders m/m", "Core Durable Goods Orders m/m",
        "Empire State Manufacturing Index", "Unemployment Claims", "Non-Farm Employment Change")},
    **{("USD", e): ("America/New_York", "10:00") for e in (
        "Revised UoM Consumer Sentiment", "Prelim UoM Consumer Sentiment", "ISM Manufacturing PMI",
        "ISM Services PMI", "CB Consumer Confidence", "JOLTS Job Openings", "New Home Sales")},
    ("EUR", "German Flash Services PMI"): ("Europe/Berlin", "09:30"),
    ("EUR", "German Flash Manufacturing PMI"): ("Europe/Berlin", "09:30"),
    # added for the D-012 six-pair confirmation (times stable over 2015-2024)
    **{("CAD", e): ("America/Toronto", "08:30") for e in (
        "Unemployment Rate", "Employment Change", "Trimmed CPI y/y", "Median CPI y/y", "CPI m/m", "Retail Sales m/m",
        "Core Retail Sales m/m", "GDP m/m")},
    **{("AUD", e): ("Australia/Sydney", "11:30") for e in (
        "Unemployment Rate", "Employment Change", "Trimmed Mean CPI q/q", "CPI q/q")},
    ("NZD", "Unemployment Rate"): ("Pacific/Auckland", "10:45"),
    ("NZD", "Employment Change q/q"): ("Pacific/Auckland", "10:45"),
    ("CHF", "SNB Policy Rate"): ("Europe/Zurich", "09:30"),
    ("GBP", "Flash Services PMI"): ("Europe/London", "09:30"),
    ("GBP", "Flash Manufacturing PMI"): ("Europe/London", "09:30"),
}
SAME_DAY_AS = {
    ("CAD", "Overnight Rate"): ("BOC Rate Statement", 0),
    ("EUR", "ECB Press Conference"): ("Main Refinancing Rate", 45),
    ("EUR", "Monetary Policy Statement"): ("Main Refinancing Rate", 0),
    ("USD", "FOMC Statement"): ("Federal Funds Rate", 0),
    ("USD", "FOMC Press Conference"): ("Federal Funds Rate", 30),
}
# anchor events and their official local release time
ANCHORS = {
    ("USD", "Non-Farm Employment Change"): ("America/New_York", ["08:30"]),
    ("USD", "CPI m/m"): ("America/New_York", ["08:30"]),
    ("USD", "Unemployment Claims"): ("America/New_York", ["08:30"]),
    ("USD", "Retail Sales m/m"): ("America/New_York", ["08:30"]),
    ("USD", "ISM Manufacturing PMI"): ("America/New_York", ["10:00"]),
    ("USD", "Federal Funds Rate"): ("America/New_York", ["14:00"]),
    ("USD", "FOMC Meeting Minutes"): ("America/New_York", ["14:00"]),
    ("EUR", "Main Refinancing Rate"): ("Europe/Berlin", ["13:45", "14:15"]),
    ("EUR", "German Flash Manufacturing PMI"): ("Europe/Berlin", ["09:30"]),
}


def parse_value(s):
    if not isinstance(s, str) or not s.strip():
        return np.nan
    s = s.strip().replace(",", "").lstrip("<>")
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)([KMBT%]?)", s)
    if not m:
        return np.nan
    v = float(m.group(1))
    return v * MULT.get(m.group(2), 1.0)


def effect_sign(detail: str) -> float:
    if not isinstance(detail, str):
        return np.nan
    if "'Actual' greater than 'Forecast' is good for currency" in detail:
        return 1.0
    if "'Actual' less than 'Forecast' is good for currency" in detail:
        return -1.0
    return np.nan   # hawkish/dovish statements, mixed effects: no numeric sign


def main() -> None:
    raw = pd.read_csv(SRC)
    df = raw.copy()
    df["row"] = np.arange(len(df))
    wall = pd.to_datetime(df["DateTime"].str[:19])
    offset = df["DateTime"].str[19:]
    df["local_date"] = wall.dt.date
    clock = df["DateTime"].str[11:19]
    df["time_quality"] = np.where(clock == "23:59:59", "all_day", np.where(clock == "00:00:00", "blank", "stated"))

    # repair 2 (stated rows): Iran without DST from 2022-09-22
    off_h = offset.str[1:3].astype(int) + offset.str[4:6].astype(int) / 60
    off_h = np.where(wall >= IRAN_NO_DST, 3.5, off_h)
    df["time_utc"] = (wall - pd.to_timedelta(off_h, unit="h")).dt.tz_localize("UTC")

    # repair 1 (blank rows): the scraper lost their time and sorted them to the top of the day.
    # Impute each event's usual release time in its home time zone, learned from its stated rows,
    # when that time is consistent (>= 80% of >= 3 stated rows). The Tehran date of the row is kept.
    stated = df["time_quality"] == "stated"
    df["home_tz"] = df["Currency"].map(HOME_TZ)
    home_clock = pd.Series(index=df.index, dtype=object)
    for tz, idx in df[stated & df["home_tz"].notna()].groupby("home_tz").groups.items():
        home_clock[idx] = df.loc[idx, "time_utc"].dt.tz_convert(tz).dt.strftime("%H:%M")
    modal = {}
    for key, s in home_clock[stated].dropna().groupby([df["Currency"], df["Event"]]):
        vc = s.value_counts()
        if vc.sum() >= 3 and vc.iloc[0] / vc.sum() >= 0.8:
            modal[key] = vc.index[0]
    tehran_fixed = lambda ts: ts.tz_convert("Asia/Tehran") if ts < pd.Timestamp(IRAN_NO_DST, tz="UTC") else ts + pd.Timedelta(hours=3.5)
    imputed = 0
    for i in np.flatnonzero((df["time_quality"] == "blank").to_numpy()):
        key = (df.at[i, "Currency"], df.at[i, "Event"])
        tz = df.at[i, "home_tz"]
        if key not in modal or not isinstance(tz, str):
            continue
        d = pd.Timestamp(df.at[i, "local_date"])
        for shift in (-1, 0, 1):   # pick the home-zone day whose Tehran date equals the row's date
            cand = pd.Timestamp(f"{(d + pd.Timedelta(days=shift)).date()} {modal[key]}").tz_localize(tz).tz_convert("UTC")
            if tehran_fixed(cand).date() == d.date():
                df.at[i, "time_utc"] = cand
                df.at[i, "time_quality"] = "imputed"
                imputed += 1
                break
    df.loc[df["time_quality"] == "blank", "time_quality"] = "date_only"

    df["actual"] = df["Actual"].map(parse_value)
    df["forecast"] = df["Forecast"].map(parse_value)
    df["previous"] = df["Previous"].map(parse_value)
    df["effect_sign"] = df["Detail"].map(effect_sign)
    df["impact"] = df["Impact"].str.split().str[0]

    # repair 1b: scheduled releases still without a time get their official schedule (public in advance)
    for i in np.flatnonzero((df["time_quality"] == "date_only").to_numpy()):
        key = (df.at[i, "Currency"], df.at[i, "Event"])
        d = pd.Timestamp(df.at[i, "local_date"])
        cand = None
        if key in OFFICIAL:
            tz, hhmm = OFFICIAL[key]
            for shift in (-1, 0, 1):
                c = pd.Timestamp(f"{(d + pd.Timedelta(days=shift)).date()} {hhmm}").tz_localize(tz).tz_convert("UTC")
                if tehran_fixed(c).date() == d.date():
                    cand = c
                    break
        elif key in SAME_DAY_AS:   # e.g. ECB press conference = rate decision + 45 min
            ref_ev, plus = SAME_DAY_AS[key]
            ref = df[(df["Currency"] == key[0]) & (df["Event"] == ref_ev) & (df["local_date"] == df.at[i, "local_date"])
                     & df["time_quality"].isin(["stated", "imputed"])]
            if len(ref):
                cand = ref["time_utc"].iloc[0] + pd.Timedelta(minutes=plus)
        if cand is not None:
            df.at[i, "time_utc"] = cand
            df.at[i, "time_quality"] = "scheduled"

    # validation against official local release times
    report = {"source": str(SRC), "sha256": sha(SRC), "rows": int(len(df)),
              "time_quality": df["time_quality"].value_counts().to_dict(), "anchors": {}}
    for (cur, ev), (tz, times) in ANCHORS.items():
        s = df[(df["Currency"] == cur) & (df["Event"] == ev) & (df["time_quality"].isin(["stated", "imputed", "scheduled"]))
               & (df["time_utc"] >= "2015-01-01") & (df["time_utc"] < "2025-01-01")]
        local = s["time_utc"].dt.tz_convert(tz).dt.strftime("%H:%M")
        ok = local.isin(times)
        report["anchors"][f"{cur} {ev}"] = {"n": int(len(s)), "match_share": round(float(ok.mean()), 3) if len(s) else None,
                                            "mismatches": local[~ok].value_counts().head(5).to_dict()}
    keep = ["time_utc", "time_quality", "home_tz", "local_date", "Currency", "impact", "Event", "actual", "forecast",
            "previous", "effect_sign", "Actual", "Forecast"]
    OUT.mkdir(parents=True, exist_ok=True)
    df[keep].to_csv(OUT / "calendar_clean.csv.gz", index=False)
    (OUT / "calendar_prep_report.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
