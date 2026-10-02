"""Frozen confirmation test for research hint H-001 (USD/JPY H1 spike continuation).

The rule is copied from docs/architecture/research-hints.md (frozen 2026-09-30)
and must not change:

* USD/JPY H1 bars built from complete groups of 12 M5 bars; OANDA bid/ask; mid
  prices for signals.
* Signal: H1 body >= 3 x ATR(14) of the preceding bars (ATR lagged one bar),
  outside 21:00-23:59 UTC.
* Entry at the spike close in the spike direction: pay the ask for a buy and
  the bid for a sell, plus 0.1 pip slippage.
* Exit: target at +0.5 x body and stop at -0.5 x body from the spike close
  (R = 0.5 x body), on the executable side (bid for a long, ask for a short),
  plus 0.1 pip slippage; 4-hour time stop at market. A bar touching both
  counts as the stop.
* Primary data: USD/JPY 2005-2014 (untouched). Secondary: EUR/JPY and GBP/JPY
  2015-2026 (not in the spike studies).
* Pass: on USD/JPY 2005-2014, mean net R > 0 with weekly-clustered t > 2 and
  an extension-first share > 0.55 (mid-price race, as in the discovery
  measurement). Secondary pairs are reported, not required.

Every spike is counted, as in the discovery measurement; a one-position-at-a-
time variant is reported for information only.

Run: python -m research.fx_lab.h001_spike_continuation_test
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.spike_retracement_study import atr, to_timeframe

ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "artifacts" / "oanda_history"
OUT = ROOT / "artifacts" / "fx_lab" / "h001_spike_continuation_test"
DATASETS = {
    "USD_JPY 2005-2014 (primary)": "usd_jpy_m5_2005_2014",
    "EUR_JPY 2015-2026 (secondary)": "eur_jpy_m5_2015_2026",
    "GBP_JPY 2015-2026 (secondary)": "gbp_jpy_m5_2015_2026",
}
K = 3.0
HOLD_M5 = 48
SLIP = 0.1 * 0.01


def load(folder: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    def read(side: str) -> pd.DataFrame:
        frame = pd.read_csv(HISTORY / folder / f"m5_{side}.csv.gz", usecols=["time", "open", "high", "low", "close"])
        frame["time"] = pd.to_datetime(frame.time, utc=True)
        return frame.drop_duplicates("time").set_index("time").sort_index()
    bid, ask = read("bid"), read("ask")
    common = bid.index.intersection(ask.index)
    return bid.loc[common], ask.loc[common]


def run(folder: str) -> pd.DataFrame:
    bid, ask = load(folder)
    mid = (bid + ask) / 2
    mid["spread"] = ask.close - bid.close
    h1 = to_timeframe(mid, 12)
    size = (h1.close - h1.open).abs() / atr(h1).shift(1)
    spikes = h1[(size >= K) & (h1.index.hour < 21)]
    times = mid.index.to_numpy()
    bh, bl, bc = bid.high.to_numpy(), bid.low.to_numpy(), bid.close.to_numpy()
    ah, al, ac = ask.high.to_numpy(), ask.low.to_numpy(), ask.close.to_numpy()
    mh, ml = mid.high.to_numpy(), mid.low.to_numpy()
    first = np.searchsorted(times, spikes.end.to_numpy(), side="left")
    entry_idx = first - 1  # the last M5 bar of the spike hour: its close is the spike close
    rows = []
    for i, spike in enumerate(spikes.itertuples()):
        begin, stop_at = first[i], min(first[i] + HOLD_M5, len(times))
        if begin >= stop_at or entry_idx[i] < 0:
            continue
        sign = 1 if spike.close > spike.open else -1
        body = abs(spike.close - spike.open)
        unit = 0.5 * body
        p0 = spike.close
        up_level, down_level = p0 + unit, p0 - unit
        target, stop = (up_level, down_level) if sign > 0 else (down_level, up_level)
        entry = ac[entry_idx[i]] + SLIP if sign > 0 else bc[entry_idx[i]] - SLIP
        # Trade on the executable side.
        exit_price, outcome, exit_i = None, "time", stop_at - 1
        for j in range(begin, stop_at):
            if sign > 0:
                hit_stop, hit_target = bl[j] <= stop, bh[j] >= target
            else:
                hit_stop, hit_target = ah[j] >= stop, al[j] <= target
            if hit_stop:
                exit_price, outcome, exit_i = stop, "stop", j
                break
            if hit_target:
                exit_price, outcome, exit_i = target, "target", j
                break
        if exit_price is None:
            exit_price = bc[exit_i] if sign > 0 else ac[exit_i]
        exit_price = exit_price - SLIP if sign > 0 else exit_price + SLIP
        net_r = sign * (exit_price - entry) / unit
        # Mid-price race, the discovery measurement.
        extend = mh[begin:stop_at] >= up_level if sign > 0 else ml[begin:stop_at] <= down_level
        retrace = ml[begin:stop_at] <= down_level if sign > 0 else mh[begin:stop_at] >= up_level
        ie = int(np.argmax(extend)) if extend.any() else None
        ir = int(np.argmax(retrace)) if retrace.any() else None
        if ie is None and ir is None:
            race = "neither"
        elif ir is None or (ie is not None and ie < ir):
            race = "extend"
        elif ie is None or ir < ie:
            race = "retrace"
        else:
            race = "ambiguous"
        rows.append({"time": spike.Index, "exit_time": times[exit_i], "sign": sign, "body_pips": body / 0.01,
                     "spread_pips": (ac[entry_idx[i]] - bc[entry_idx[i]]) / 0.01, "outcome": outcome,
                     "net_r": net_r, "race": race})
    return pd.DataFrame(rows)


def clustered_t(frame: pd.DataFrame) -> float:
    r = frame.net_r.to_numpy()
    if len(r) < 3:
        return 0.0
    weeks = pd.to_datetime(frame.time, utc=True).dt.tz_localize(None).dt.to_period("W").astype(str).to_numpy()
    resid = pd.Series(r - r.mean()).groupby(weeks).sum().to_numpy()
    se = math.sqrt((resid ** 2).sum()) / len(r)
    return float(r.mean() / se) if se > 0 else 0.0


def one_at_a_time(frame: pd.DataFrame) -> pd.DataFrame:
    keep, busy_until = [], pd.Timestamp.min.tz_localize("UTC")
    for row in frame.itertuples():
        if row.time >= busy_until:
            keep.append(row.Index)
            busy_until = pd.Timestamp(row.exit_time)
    return frame.loc[keep]


def summary(frame: pd.DataFrame) -> dict:
    decided = frame[frame.race.isin(["extend", "retrace"])]
    return {"spikes": len(frame),
            "extension_first_share": round(float((decided.race == "extend").mean()), 3) if len(decided) else None,
            "mean_net_r": round(float(frame.net_r.mean()), 3),
            "clustered_t": round(clustered_t(frame), 2),
            "target_stop_time": frame.outcome.value_counts().to_dict(),
            "median_body_pips": round(float(frame.body_pips.median()), 1),
            "median_spread_pips": round(float(frame.spread_pips.median()), 2)}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    report = {}
    for label, folder in DATASETS.items():
        if not (HISTORY / folder / "m5_bid.csv.gz").exists():
            report[label] = "data missing"
            continue
        trades = run(folder)
        trades.to_csv(OUT / f"{folder}.csv.gz", index=False, compression="gzip")
        by_year = trades.groupby(pd.to_datetime(trades.time, utc=True).dt.year).apply(
            lambda g: {"n": len(g), "mean_r": round(float(g.net_r.mean()), 3),
                       "ext_share": round(float((g[g.race.isin(["extend", "retrace"])].race == "extend").mean()), 2)},
            include_groups=False).to_dict()
        report[label] = {"all_spikes": summary(trades), "one_position_at_a_time": summary(one_at_a_time(trades)),
                         "by_year": by_year}
    primary = report.get("USD_JPY 2005-2014 (primary)")
    if isinstance(primary, dict):
        s = primary["all_spikes"]
        report["verdict"] = {"pass": bool(s["mean_net_r"] > 0 and s["clustered_t"] > 2 and (s["extension_first_share"] or 0) > 0.55),
                             "criteria": "USD/JPY 2005-2014: mean net R > 0, weekly-clustered t > 2, extension-first share > 0.55"}
    (OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
