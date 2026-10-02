"""Do sudden large moves retrace 50%? Barrier-race event study, EUR/USD and USD/JPY.

Pre-registered before any run (2026-09-30):

* Data: OANDA M5 bid/ask 2015-2026, mid prices. M15 and H1 bars are built from
  complete groups of M5 bars (labelled by start time).
* Spike: a bar whose body |close - open| is at least k x ATR(14) of the bars
  before it (ATR lagged one bar, so the spike does not inflate its own yardstick).
  Timeframes M5, M15, H1; k in {2, 3, 4}. Rollover bars (21:00-23:59 UTC) are
  excluded because spreads blow out there.
* Race: from the spike bar's close P0, with move M = body, the retrace level is
  P0 - 0.5M and the extension level is P0 + 0.5M (signed by the spike
  direction). The following M5 mid path is scanned until one is touched or the
  horizon (1h, 4h, 24h) ends. A bar touching both is "ambiguous" and dropped from
  the hit share. Under a driftless random walk the two symmetric levels are hit
  first equally often, so retrace_share = 0.5 is the null.
* Control: ordinary bars with body in [1, 1.5) x ATR on the same timeframe and
  the same race, to separate "big moves reverse" from "all moves reverse".
* Fade economics: sell (buy) at P0 against the spike, take profit at the retrace
  level, stop at the extension level, otherwise close at the horizon. Result in
  units of 0.5M, minus the spread at P0 in the same units. Weekly-clustered t.
* Splits reported: session of the spike bar, US release time (bar covers 08:30,
  10:00 or 14:00 New York time on a weekday, a calendar-free proxy).
* Decision rule: discovery = spikes before 2019-01-01, validation = after.
  Among spike cells (timeframe, k, horizon) with >= 30 discovery events per pair,
  a cell is a candidate if fade mean R after spread > 0 on BOTH pairs with
  clustered t > 2 on the combined discovery sample. The best candidate by
  combined discovery mean R is read on validation and is worth a trade-level
  backtest only if validation mean R after spread is > 0 on BOTH pairs.
  No grid, split or rule changes after results are seen.

Run one pair: python -m research.fx_lab.spike_retracement_study --pair EUR_USD
Report:       python -m research.fx_lab.spike_retracement_study --report
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "fx_lab" / "spike_retracement_20260930"
SPLIT = pd.Timestamp("2019-01-01", tz="UTC")
PAIRS = {
    "EUR_USD": [ROOT / "artifacts/oanda_rule_based_oos/eurusd_2015_2019/raw", ROOT / "artifacts/oanda_rule_based/raw"],
    "USD_JPY": [ROOT / "artifacts/oanda_rule_based_oos/usdjpy/raw"],
}
TIMEFRAMES = {"M5": 1, "M15": 3, "H1": 12}  # M5 bars per bar
K_VALUES = (2.0, 3.0, 4.0)
CONTROL = (1.0, 1.5)
HORIZONS = {"1h": 12, "4h": 48, "24h": 288}  # M5 bars
RELEASES_NY = ((8, 30), (10, 0), (14, 0))


def load_m5(pair: str) -> pd.DataFrame:
    def read(side: str) -> pd.DataFrame:
        frames = [pd.read_csv(path / f"m5_{side}.csv.gz", usecols=["time", "open", "high", "low", "close"])
                  for path in PAIRS[pair]]
        frame = pd.concat(frames, ignore_index=True)
        frame["time"] = pd.to_datetime(frame.time, utc=True)
        return frame.drop_duplicates("time").set_index("time").sort_index()
    bid, ask = read("bid"), read("ask")
    common = bid.index.intersection(ask.index)
    bid, ask = bid.loc[common], ask.loc[common]
    mid = (bid + ask) / 2
    mid["spread"] = ask.close - bid.close
    return mid


def to_timeframe(m5: pd.DataFrame, per_bar: int) -> pd.DataFrame:
    if per_bar == 1:
        out = m5.copy()
        out["end"] = out.index + pd.Timedelta(minutes=5)
        return out
    minutes = 5 * per_bar
    key = m5.index.floor(f"{minutes}min")
    groups = m5.groupby(key)
    out = groups.agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                     close=("close", "last"), spread=("spread", "last"))
    out = out[groups.size() == per_bar]
    out["end"] = out.index + pd.Timedelta(minutes=minutes)
    return out


def atr(frame: pd.DataFrame, period: int = 14) -> pd.Series:
    prev = frame.close.shift(1)
    tr = pd.concat([frame.high - frame.low, (frame.high - prev).abs(), (frame.low - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def session(hour: int) -> str:
    if hour < 7:
        return "asia"
    if hour < 12:
        return "london"
    if hour < 16:
        return "ny_overlap"
    return "ny_late"


def release_time(start: pd.DatetimeIndex, end: pd.DatetimeIndex) -> np.ndarray:
    """True when [start, end) covers a US release minute in New York time on a weekday."""
    start_ny, end_ny = start.tz_convert("America/New_York"), end.tz_convert("America/New_York")
    start_min = start_ny.hour * 60 + start_ny.minute
    end_min = end_ny.hour * 60 + end_ny.minute
    end_min = np.where(end_min <= start_min, end_min + 24 * 60, end_min)
    hit = np.zeros(len(start), dtype=bool)
    for hour, minute in RELEASES_NY:
        t = hour * 60 + minute
        hit |= (start_min <= t) & (t < end_min)
    return hit & (start_ny.dayofweek < 5)


def race(m5: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    times = m5.index.to_numpy()
    high, low, close = m5.high.to_numpy(), m5.low.to_numpy(), m5.close.to_numpy()
    first = np.searchsorted(times, events.end.to_numpy(), side="left")
    rows = []
    for i, event in enumerate(events.itertuples()):
        sign, p0, half = event.sign, event.close, 0.5 * event.body
        retrace, extend = p0 - sign * half, p0 + sign * half
        begin = first[i]
        for name, bars in HORIZONS.items():
            stop = min(begin + bars, len(times))
            if begin >= stop:
                continue
            h, l = high[begin:stop], low[begin:stop]
            hit_r = (l <= retrace) if sign > 0 else (h >= retrace)
            hit_e = (h >= extend) if sign > 0 else (l <= extend)
            idx_r = int(np.argmax(hit_r)) if hit_r.any() else None
            idx_e = int(np.argmax(hit_e)) if hit_e.any() else None
            if idx_r is None and idx_e is None:
                outcome = "neither"
                fade = -sign * (close[stop - 1] - p0) / half
            elif idx_e is None or (idx_r is not None and idx_r < idx_e):
                outcome, fade = "retrace", 1.0
            elif idx_r is None or idx_e < idx_r:
                outcome, fade = "extend", -1.0
            else:
                outcome, fade = "ambiguous", -1.0  # conservative: assume the stop filled first
            rows.append({"time": event.Index, "horizon": name, "outcome": outcome,
                         "fade_r": fade - event.spread / half})
    return pd.DataFrame(rows)


def events_for(frame: pd.DataFrame, low_k: float, high_k: float | None) -> pd.DataFrame:
    yardstick = atr(frame).shift(1)
    body = (frame.close - frame.open)
    size = body.abs() / yardstick
    mask = size >= low_k
    if high_k is not None:
        mask &= size < high_k
    mask &= frame.index.hour < 21
    picked = frame[mask.fillna(False)].copy()
    picked["body"] = body[picked.index].abs()
    picked["sign"] = np.sign(body[picked.index])
    picked = picked[picked.sign != 0]
    picked["release"] = release_time(picked.index, pd.DatetimeIndex(picked.end))
    picked["session"] = [session(t.hour) for t in picked.index]
    return picked


def run_pair(pair: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    m5 = load_m5(pair)
    frames = []
    for tf, per_bar in TIMEFRAMES.items():
        bars = to_timeframe(m5, per_bar)
        cells = [(f"k{k:g}", k, None) for k in K_VALUES] + [("control", *CONTROL)]
        for label, low_k, high_k in cells:
            events = events_for(bars, low_k, high_k)
            if label == "control" and len(events) > 20000:
                events = events.sample(20000, random_state=7).sort_index()
            result = race(m5, events)
            meta = events[["release", "session", "body", "spread"]]
            result = result.merge(meta, left_on="time", right_index=True)
            result.insert(0, "cell", label)
            result.insert(0, "tf", tf)
            frames.append(result)
            print(json.dumps({"pair": pair, "tf": tf, "cell": label, "events": len(events)}), flush=True)
    ledger = pd.concat(frames, ignore_index=True)
    ledger.insert(0, "pair", pair)
    ledger.to_csv(OUT / f"{pair.lower()}_events.csv.gz", index=False, compression="gzip")


def clustered_t(frame: pd.DataFrame) -> float:
    if len(frame) < 3:
        return 0.0
    r = frame.fade_r.to_numpy()
    mean = r.mean()
    weeks = pd.to_datetime(frame.time, utc=True).dt.to_period("W").astype(str).to_numpy()
    resid = pd.Series(r - mean).groupby(weeks).sum().to_numpy()
    se = math.sqrt((resid ** 2).sum()) / len(r)
    return float(mean / se) if se > 0 else 0.0


def describe(frame: pd.DataFrame) -> dict:
    decided = frame[frame.outcome.isin(["retrace", "extend"])]
    return {
        "events": len(frame),
        "retrace_share": round(float((decided.outcome == "retrace").mean()), 3) if len(decided) else None,
        "neither": round(float((frame.outcome == "neither").mean()), 3),
        "ambiguous": round(float((frame.outcome == "ambiguous").mean()), 3),
        "gross_r": round(float((frame.fade_r + frame.spread / (0.5 * frame.body)).mean()), 3),
        "fade_r": round(float(frame.fade_r.mean()), 3),
        "t": round(clustered_t(frame), 2),
    }


def report() -> None:
    ledger = pd.concat([pd.read_csv(OUT / f"{pair.lower()}_events.csv.gz") for pair in PAIRS], ignore_index=True)
    ledger["when"] = pd.to_datetime(ledger.time, utc=True)
    ledger["period"] = np.where(ledger.when < SPLIT, "discovery", "validation")
    rows = []
    for keys, part in ledger.groupby(["tf", "cell", "horizon", "pair", "period"]):
        rows.append(dict(zip(["tf", "cell", "horizon", "pair", "period"], keys), **describe(part)))
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "summary.csv", index=False)

    splits = []
    for column in ("release", "session"):
        for keys, part in ledger[ledger.cell != "control"].groupby(["tf", "cell", "horizon", column]):
            splits.append(dict(zip(["tf", "cell", "horizon", "split"], keys), split_by=column, **describe(part)))
    pd.DataFrame(splits).to_csv(OUT / "splits.csv", index=False)

    candidates = []
    for (tf, cell, horizon), part in ledger[ledger.cell != "control"].groupby(["tf", "cell", "horizon"]):
        disc = part[part.period == "discovery"]
        per_pair = {pair: disc[disc.pair == pair] for pair in PAIRS}
        if any(len(frame) < 30 for frame in per_pair.values()):
            continue
        if all(frame.fade_r.mean() > 0 for frame in per_pair.values()) and clustered_t(disc) > 2:
            candidates.append((float(disc.fade_r.mean()), tf, cell, horizon))
    verdict: dict = {"candidates": [list(item[1:]) for item in sorted(candidates, reverse=True)]}
    if candidates:
        _, tf, cell, horizon = sorted(candidates, reverse=True)[0]
        val = ledger[(ledger.tf == tf) & (ledger.cell == cell) & (ledger.horizon == horizon) & (ledger.period == "validation")]
        verdict.update(selected=[tf, cell, horizon],
                       validation={pair: describe(val[val.pair == pair]) for pair in PAIRS},
                       validation_positive_both=all(val[val.pair == pair].fade_r.mean() > 0 for pair in PAIRS))
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")
    view = table.pivot_table(index=["tf", "cell", "horizon"], columns=["pair", "period"],
                             values=["retrace_share", "fade_r", "events"], aggfunc="first")
    view.columns = [f"{v}_{p[:3]}_{d[:3]}" for v, p, d in view.columns]
    with pd.option_context("display.width", 260, "display.max_rows", 200, "display.max_columns", 40):
        print(view.to_string())
    print(json.dumps(verdict, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pair", choices=sorted(PAIRS))
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.report:
        report()
    elif args.pair:
        run_pair(args.pair)
    else:
        parser.error("use --pair or --report")


if __name__ == "__main__":
    main()
