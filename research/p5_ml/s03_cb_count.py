"""Feasibility count for the semantic-news idea: how many F0 development events fall near a central-bank
communication of either currency in the pair? Counts only; reads no outcomes.

Run:  python -m research.p5_ml.s03_cb_count
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from research.p5_ml.s01_replication import ART
from research.p5_ml.s03_eurusd_screen import build_events

OUT = ART / "p5_ml/s03_cb_count"
PAIRS = ["EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF"]
CB = {  # central-bank communications by currency (event-name patterns in the archive)
    "USD": r"FOMC|Federal Funds Rate|Fed Chair|Fed Announcement|Fed Monetary Policy Report",
    "EUR": r"ECB|Main Refinancing Rate|Monetary Policy Statement|Deposit Facility",
    "GBP": r"BOE|MPC|Official Bank Rate|Monetary Policy Summary|Monetary Policy Report|Bank Rate",
    "JPY": r"BOJ|Monetary Policy Statement",
    "AUD": r"RBA|Cash Rate|Monetary Policy Meeting Minutes",
    "NZD": r"RBNZ|Official Cash Rate",
    "CAD": r"BOC|Overnight Rate",
    "CHF": r"SNB",
}
DECISION = r"Rate Statement|Federal Funds Rate|Main Refinancing Rate|Official Bank Rate|Policy Rate|Cash Rate|Overnight Rate|Monetary Policy Statement|FOMC Statement|Monetary Policy Assessment"
WINDOWS = {"in_bar": 1, "within_4h": 4, "within_24h": 24}   # release in [t - w hours, t)
TIMED = ("stated", "imputed", "scheduled")


def main() -> None:
    cal = pd.read_csv(ART / "p5_ml/s02_data/calendar_clean.csv.gz")
    cal["time_utc"] = pd.to_datetime(cal["time_utc"], utc=True, format="ISO8601").dt.tz_localize(None)
    dev = (cal["local_date"] >= "2015-01-01") & (cal["local_date"] < "2024-05-03")
    cb = pd.concat([cal[(cal["Currency"] == c) & cal["Event"].str.contains(p, regex=True)] for c, p in CB.items()])
    cb = cb[dev.loc[cb.index]]
    cb["kind"] = np.where(cb["Event"].str.contains(DECISION, regex=True), "decision", "other (speech, minutes, presser)")
    report = {"study": "s03_cb_count", "cb_events_dev": {}, "pairs": {}}
    for c in CB:
        s = cb[cb["Currency"] == c]
        report["cb_events_dev"][c] = {"total": int(len(s)), "timed": int(s["time_quality"].isin(TIMED).sum()),
                                      "decisions_timed": int((s["time_quality"].isin(TIMED) & (s["kind"] == "decision")).sum())}
    timed = cb[cb["time_quality"].isin(TIMED)]
    for p in PAIRS:
        base, quote = p.split("_")
        raw = ART / ("oanda_profile5/raw" if p == "EUR_USD" else f"oanda_profile5_{p.replace('_', '').lower()}/raw")
        t = build_events(raw)["t"].dt.tz_localize(None).to_numpy()
        res = {"events": int(len(t))}
        for kind in ("any", "decision"):
            sel = timed[timed["Currency"].isin([base, quote])]
            if kind == "decision":
                sel = sel[sel["kind"] == "decision"]
            ct = np.sort(sel["time_utc"].to_numpy())
            for w, hrs in WINDOWS.items():
                lo = np.searchsorted(ct, t - np.timedelta64(hrs, "h"), side="left")
                hi = np.searchsorted(ct, t, side="left")
                res[f"{kind}_{w}"] = int((hi > lo).sum())
        report["pairs"][p] = res
        print(f"{p}: done", flush=True)
    tot = {k: sum(v[k] for v in report["pairs"].values()) for k in next(iter(report["pairs"].values()))}
    report["total"] = tot
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2))

    print("\nCB communications in development period (timed / total; timed decisions):")
    print("  " + ", ".join(f"{c} {v['timed']}/{v['total']} ({v['decisions_timed']})" for c, v in report["cb_events_dev"].items()))
    cols = [f"{k}_{w}" for k in ("any", "decision") for w in WINDOWS]
    print(f"\n{'pair':<9}{'events':>7}" + "".join(f"{c:>20}" for c in cols))
    for p, v in {**report["pairs"], "TOTAL": tot}.items():
        print(f"{p:<9}{v['events']:>7}" + "".join(f"{v[c]:>20}" for c in cols))
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
