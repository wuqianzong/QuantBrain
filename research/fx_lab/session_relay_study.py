"""Asia explores, Europe confirms, the US reverses then restarts (pre-registered 2026-10-01).

User hypothesis: Asia sets a mild direction, Europe follows it, and the US first
moves against the Asia+Europe move (to make room) and then resumes the trend.

Sessions, by local exchange time (DST handled):
  Asia     08:00 Tokyo -> 08:00 London
  Europe   08:00 London -> 08:00 New York
  US early 08:00 -> 11:00 New York
  US late  11:00 -> 16:45 New York (before the 17:00 rollover)
Data: OANDA M15 bid/ask, 7 USD majors, 2005-2014 and 2015-2026 (reported
separately). Session returns use the mid at the boundary bars' opens, in
basis points.

Claims:
  C1 volatility rises Asia < Europe < US (mean absolute return per hour)
  C2 Europe follows Asia: P(sign Europe = sign Asia) > 0.5, positive correlation
  C3 US early reverses Asia+Europe: negative correlation / P(opposite) > 0.5
  C4 US late resumes Asia+Europe: positive correlation / P(same) > 0.5
Trades, on "confirmed" days (sign Asia = sign Europe), direction d = that sign:
  FADE     at 08:00 NY go against d, exit 11:00 NY
  REJOIN   at 11:00 NY go with d, exit 16:45 NY
Bid/ask fills at bar opens plus 0.1 pip slippage per side. Each day's
portfolio return is the mean over pairs that traded; t is over days.
Pass (per trade): in BOTH periods mean net > 0 with t > 2 and at least 5 of 7
pairs positive. A secondary "strong" filter (|Asia + Europe| >= 0.5 x the
trailing 20-day mean daily range) is reported, not judged.

Run: python -m research.fx_lab.session_relay_study
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.data import MAJORS, PIP
from research.fx_lab.flow_effects_study import fx_m15, local

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "fx_lab" / "session_relay_20261001"
PERIODS = {"2005-2014": ("2005-01-01", "2015-01-01"), "2015-2026": ("2015-01-01", "2026-09-05")}
SLIP = 0.1


def boundaries(day: pd.Timestamp) -> dict:
    return {"asia": local(day - pd.Timedelta(days=0), "08:00", "Asia/Tokyo"),
            "europe": local(day, "08:00", "Europe/London"),
            "us": local(day, "08:00", "America/New_York"),
            "us_mid": local(day, "11:00", "America/New_York"),
            "us_end": local(day, "16:45", "America/New_York")}


def pair_days(pair: str) -> pd.DataFrame:
    frame = fx_m15(pair)
    mid_open = (frame.ao + frame.bo) / 2
    daily_range = (((frame.ah if "ah" in frame else frame.ao) - frame.bo)).abs()  # placeholder, replaced below
    del daily_range
    rows = []
    for day in pd.bdate_range("2005-01-03", "2026-09-04"):
        b = boundaries(day)
        if not all(t in frame.index for t in b.values()):
            continue
        m = {k: mid_open.loc[t] for k, t in b.items()}
        bps = lambda a, z: (m[z] / m[a] - 1) * 1e4  # noqa: E731
        rows.append({"day": day, "pair": pair, "asia": bps("asia", "europe"), "europe": bps("europe", "us"),
                     "us_early": bps("us", "us_mid"), "us_late": bps("us_mid", "us_end"),
                     "spread_us": (frame.loc[b["us"]].ao - frame.loc[b["us"]].bo) / m["us"] * 1e4,
                     "spread_mid": (frame.loc[b["us_mid"]].ao - frame.loc[b["us_mid"]].bo) / m["us_mid"] * 1e4,
                     "spread_end": (frame.loc[b["us_end"]].ao - frame.loc[b["us_end"]].bo) / m["us_end"] * 1e4,
                     "slip_bps": SLIP * PIP[pair] / m["us"] * 1e4,
                     "hours": {k: (b[z] - b[a]).total_seconds() / 3600 for k, (a, z) in
                               {"asia": ("asia", "europe"), "europe": ("europe", "us"),
                                "us_early": ("us", "us_mid"), "us_late": ("us_mid", "us_end")}.items()}})
    out = pd.DataFrame(rows)
    hours = pd.DataFrame(list(out.pop("hours")))
    for c in hours:
        out[f"h_{c}"] = hours[c].values
    out["size"] = (out.asia + out.europe + out.us_early + out.us_late).abs()
    out["avg_move"] = out["size"].rolling(20, min_periods=10).mean().shift(1)
    return out


def t_stat(x: pd.Series) -> float:
    return float(x.mean() / x.std(ddof=1) * math.sqrt(len(x))) if len(x) > 2 and x.std(ddof=1) > 0 else 0.0


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = pd.concat([pair_days(p) for p in MAJORS], ignore_index=True)
    data["ae"] = data.asia + data.europe
    data["confirmed"] = np.sign(data.asia) == np.sign(data.europe)
    d = np.sign(data.ae)
    # Net trade returns: round trip pays half-spread at each end plus slippage each side.
    data["fade_net"] = -d * data.us_early - (data.spread_us + data.spread_mid) / 2 - 2 * data.slip_bps
    data["rejoin_net"] = d * data.us_late - (data.spread_mid + data.spread_end) / 2 - 2 * data.slip_bps
    data["fade_gross"], data["rejoin_gross"] = -d * data.us_early, d * data.us_late
    data["strong"] = data.ae.abs() >= 0.5 * data.avg_move
    data.to_csv(OUT / "session_days.csv.gz", index=False, compression="gzip")

    report = {}
    for period, (s, e) in PERIODS.items():
        p = data[(data.day >= s) & (data.day < e)]
        vol = {k: round(float((p[k].abs() / p[f"h_{k}"]).mean()), 2) for k in ("asia", "europe", "us_early", "us_late")}
        same = lambda a, b: round(float((np.sign(p[a]) == np.sign(p[b]))[(p[a] != 0) & (p[b] != 0)].mean()), 3)  # noqa: E731
        claims = {
            "C1 mean |return| per hour (bps)": vol,
            "C2 P(Europe same sign as Asia)": same("asia", "europe"),
            "C2 corr(Asia, Europe)": round(float(p.asia.corr(p.europe)), 3),
            "C3 P(US early opposite Asia+Europe)": round(float((np.sign(p.us_early) == -np.sign(p.ae))[(p.us_early != 0) & (p.ae != 0)].mean()), 3),
            "C3 corr(Asia+Europe, US early)": round(float(p.ae.corr(p.us_early)), 3),
            "C4 P(US late same as Asia+Europe)": round(float((np.sign(p.us_late) == np.sign(p.ae))[(p.us_late != 0) & (p.ae != 0)].mean()), 3),
            "C4 corr(Asia+Europe, US late)": round(float(p.ae.corr(p.us_late)), 3),
            "corr(US early, US late)": round(float(p.us_early.corr(p.us_late)), 3),
        }
        trades = {}
        for subset_name, mask in (("confirmed", p.confirmed), ("confirmed+strong", p.confirmed & p.strong)):
            q = p[mask]
            for trade in ("fade", "rejoin"):
                daily = q.groupby("day")[f"{trade}_net"].mean()
                gross = q.groupby("day")[f"{trade}_gross"].mean()
                by_pair = q.groupby("pair")[f"{trade}_net"].mean()
                trades[f"{trade} on {subset_name}"] = {
                    "days": len(daily), "mean_net_bps": round(float(daily.mean()), 2), "t": round(t_stat(daily), 2),
                    "mean_gross_bps": round(float(gross.mean()), 2), "t_gross": round(t_stat(gross), 2),
                    "positive_pairs": int((by_pair > 0).sum()), "by_pair_net": by_pair.round(2).to_dict()}
        report[period] = {"claims": claims, "trades": trades}
    verdict = {}
    for trade in ("fade", "rejoin"):
        rows = [report[p]["trades"][f"{trade} on confirmed"] for p in PERIODS]
        verdict[trade] = bool(all(r["mean_net_bps"] > 0 and r["t"] > 2 and r["positive_pairs"] >= 5 for r in rows))
    report["verdict"] = verdict
    (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
