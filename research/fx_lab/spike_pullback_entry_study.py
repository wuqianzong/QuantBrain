"""Join a spike at its 50% pullback: limit order in the spike direction.

Pre-registered before any run (2026-09-30), after spike_retracement_study showed
that fading spikes has no edge:

* Spikes as in spike_retracement_study: bar body >= k x lagged ATR(14), k in
  {2, 3, 4}, timeframes M5, M15, H1, rollover bars excluded, mid prices.
* Entry: a limit order in the spike direction at L = close - 0.5 x body (for an
  up spike), valid for 12 bars of the spike timeframe after the spike closes. It
  fills when the M5 mid trades through L by half the spike-bar spread.
* Exits, R unit = 0.5 x body (the stop distance):
    A  1:1  target at the spike close, stop at the spike open
    B  2:1  target at close + 0.5 x body, stop at the spike open
  24h time stop after the fill at the M5 mid close. On the fill bar only the stop
  is checked; a later bar touching both counts as the stop. The spike-bar spread
  is charged once per trade.
* Filter: all spikes, and only spikes in the direction of the H4 trend (last
  completed H4 close vs its EMA(200)).
* Decision rule: discovery = spikes before 2019-01-01, validation = after.
  A cell (timeframe, k, exit, filter) with >= 30 discovery trades per pair is a
  candidate if mean net R > 0 on BOTH pairs in discovery and the combined
  weekly-clustered t > 2. The best candidate by combined discovery mean R is
  read on validation and is worth a full backtest only if validation mean net
  R is > 0 on BOTH pairs. No grid, split or rule changes after results are seen.

Run one pair: python -m research.fx_lab.spike_pullback_entry_study --pair EUR_USD
Report:       python -m research.fx_lab.spike_pullback_entry_study --report
"""
from __future__ import annotations

import argparse
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.spike_retracement_study import (
    K_VALUES,
    PAIRS,
    SPLIT,
    TIMEFRAMES,
    clustered_t,
    events_for,
    load_m5,
    to_timeframe,
)

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "fx_lab" / "spike_pullback_entry_20260930"
FILL_BARS = 12
HOLD_M5 = 288
EXITS = {"A_1to1": 1.0, "B_2to1": 2.0}  # target distance in R


def h4_trend(m5: pd.DataFrame) -> pd.DataFrame:
    h4 = m5.close.groupby(m5.index.floor("4h")).last().to_frame("close")
    h4["trend"] = np.sign(h4.close - h4.close.ewm(span=200, adjust=False).mean())
    h4["known"] = h4.index + pd.Timedelta(hours=4)
    return h4.iloc[200:][["known", "trend"]].sort_values("known")


def simulate(m5: pd.DataFrame, events: pd.DataFrame, per_bar: int) -> pd.DataFrame:
    times = m5.index.to_numpy()
    high, low, close = m5.high.to_numpy(), m5.low.to_numpy(), m5.close.to_numpy()
    first = np.searchsorted(times, events.end.to_numpy(), side="left")
    rows = []
    for i, event in enumerate(events.itertuples()):
        sign, unit, half_spread = event.sign, 0.5 * event.body, 0.5 * event.spread
        entry = event.close - sign * unit
        stop = entry - sign * unit
        window = slice(first[i], min(first[i] + FILL_BARS * per_bar, len(times)))
        through = (low[window] <= entry - half_spread) if sign > 0 else (high[window] >= entry + half_spread)
        if not through.any():
            rows.append({"time": event.Index, "exit": None, "filled": False})
            continue
        fill = window.start + int(np.argmax(through))
        for exit_name, target_r in EXITS.items():
            target = entry + sign * target_r * unit
            end = min(fill + HOLD_M5, len(times))
            h, l = high[fill:end], low[fill:end]
            hit_stop = (l <= stop) if sign > 0 else (h >= stop)
            hit_target = (h >= target) if sign > 0 else (l <= target)
            hit_target[0] = False
            idx_s = int(np.argmax(hit_stop)) if hit_stop.any() else None
            idx_t = int(np.argmax(hit_target)) if hit_target.any() else None
            if idx_s is not None and (idx_t is None or idx_s <= idx_t):
                gross, outcome = -1.0, "stop"
            elif idx_t is not None:
                gross, outcome = target_r, "target"
            else:
                gross, outcome = sign * (close[end - 1] - entry) / unit, "time"
            rows.append({"time": event.Index, "exit": exit_name, "filled": True, "outcome": outcome,
                         "gross_r": gross, "net_r": gross - event.spread / unit})
    return pd.DataFrame(rows)


def run_pair(pair: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    m5 = load_m5(pair)
    trend = h4_trend(m5)
    frames = []
    for tf, per_bar in TIMEFRAMES.items():
        bars = to_timeframe(m5, per_bar)
        for k in K_VALUES:
            events = events_for(bars, k, None)
            aligned = pd.merge_asof(events[["end"]].reset_index().sort_values("end"), trend,
                                    left_on="end", right_on="known").set_index("time")
            events["with_trend"] = (aligned.trend.reindex(events.index) == events.sign).to_numpy()
            result = simulate(m5, events, per_bar)
            result = result.merge(events[["with_trend"]], left_on="time", right_index=True)
            result.insert(0, "k", f"k{k:g}")
            result.insert(0, "tf", tf)
            frames.append(result)
            print(json.dumps({"pair": pair, "tf": tf, "k": k, "spikes": len(events),
                              "fill_rate": round(float(result.drop_duplicates("time").filled.mean()), 3)}), flush=True)
    ledger = pd.concat(frames, ignore_index=True)
    ledger.insert(0, "pair", pair)
    ledger.to_csv(OUT / f"{pair.lower()}_trades.csv.gz", index=False, compression="gzip")


def describe(frame: pd.DataFrame) -> dict:
    return {"trades": len(frame),
            "target_share": round(float((frame.outcome == "target").mean()), 3) if len(frame) else None,
            "gross_r": round(float(frame.gross_r.mean()), 3) if len(frame) else None,
            "net_r": round(float(frame.net_r.mean()), 3) if len(frame) else None,
            "t": round(clustered_t(frame.rename(columns={"net_r": "fade_r"})), 2)}


def report() -> None:
    warnings.filterwarnings("ignore", category=UserWarning)
    ledger = pd.concat([pd.read_csv(OUT / f"{pair.lower()}_trades.csv.gz") for pair in PAIRS], ignore_index=True)
    ledger["when"] = pd.to_datetime(ledger.time, utc=True)
    ledger["period"] = np.where(ledger.when < SPLIT, "discovery", "validation")
    spikes = ledger.drop_duplicates(["pair", "tf", "k", "time"])
    fills = spikes.groupby(["tf", "k", "pair"]).filled.mean().round(3).unstack("pair")
    trades = ledger[ledger.filled.astype(bool)].copy()
    variants = {"all": trades, "with_trend": trades[trades.with_trend.astype(bool)]}
    rows, candidates = [], []
    for filter_name, frame in variants.items():
        for (tf, k, exit_name), part in frame.groupby(["tf", "k", "exit"]):
            row = {"filter": filter_name, "tf": tf, "k": k, "exit": exit_name}
            for pair in PAIRS:
                for period in ("discovery", "validation"):
                    stats = describe(part[(part.pair == pair) & (part.period == period)])
                    row.update({f"{pair[:3]}_{period[:3]}_{key}": value for key, value in stats.items()
                                if key in ("trades", "target_share", "gross_r", "net_r")})
            disc = part[part.period == "discovery"]
            row["disc_t"] = describe(disc)["t"]
            rows.append(row)
            per_pair = [disc[disc.pair == pair] for pair in PAIRS]
            if all(len(p) >= 30 and p.net_r.mean() > 0 for p in per_pair) and row["disc_t"] > 2:
                candidates.append((float(disc.net_r.mean()), filter_name, tf, k, exit_name))
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "summary.csv", index=False)
    verdict: dict = {"candidates": [list(item[1:]) for item in sorted(candidates, reverse=True)]}
    if candidates:
        _, filter_name, tf, k, exit_name = sorted(candidates, reverse=True)[0]
        frame = variants[filter_name]
        val = frame[(frame.tf == tf) & (frame.k == k) & (frame.exit == exit_name) & (frame.period == "validation")]
        verdict.update(selected=[filter_name, tf, k, exit_name],
                       validation={pair: describe(val[val.pair == pair]) for pair in PAIRS},
                       validation_positive_both=all(val[val.pair == pair].net_r.mean() > 0 for pair in PAIRS))
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1), encoding="utf-8")
    with pd.option_context("display.width", 280, "display.max_rows", 200, "display.max_columns", 40):
        print("fill rate\n", fills.to_string())
        print(table.to_string(index=False))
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
