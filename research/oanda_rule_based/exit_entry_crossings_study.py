"""Does the number of times price has crossed the entry price tell us the
trade is about to fail, so the exit can leave at entry instead of waiting
for the stop?

Crossing: the M5 close mark (bid for BUY, ask for SELL, in R) moves from
>= +band to <= -band or back. band in {0, 0.1, 0.25} R; band 0 counts every
sign change.

Part A, information test. One snapshot per trade at fixed ages (24h, 48h,
72h; only trades still open then), so no trade counts twice. For each
crossing count bucket: share of trades that end at a loss, mean remaining
R (final - mark now). AUC of crossings for "final net_r < 0", with
trade-bootstrap CI. AUC 0.5 = no information.

Part B, exit rule. Close the trade at the M5 close where the N-th crossing
completes (price has just come back through entry, mark about -band).
delta = mark at that close - final net_r. Compared with a placebo that
closes the same number of trades at a random M5 bar of similar age
(0.75x-1.25x), and reported per era.

Run: python -m research.oanda_rule_based.exit_entry_crossings_study
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.exit_path_chop_study import ERAS, UNITS

OUT = Path("artifacts/oanda_rule_based_exit_switch/entry_crossings")
RNG = np.random.default_rng(23)
BANDS = [0.0, 0.1, 0.25]
NS = [1, 2, 3, 4, 6, 8]
AGES = [24, 48, 72]


def load_paths() -> list[dict]:
    out = []
    for era, (trade_path, raw) in ERAS.items():
        trades = pd.read_csv(trade_path)
        trades["entry_time"] = pd.to_datetime(trades.entry_time, utc=True)
        trades["exit_time"] = pd.to_datetime(trades.exit_time, utc=True)
        if "initial_risk_usd" not in trades:
            trades["initial_risk_usd"] = (trades.net_usd / trades.net_r).abs()
        px = {s: pd.read_csv(raw / f"m5_{s}.csv.gz", usecols=["time", "close"], parse_dates=["time"]).set_index("time").close for s in ("bid", "ask")}
        for tid, t in trades.iterrows():
            if not np.isfinite(t.initial_risk_usd) or t.initial_risk_usd <= 0:
                continue
            d = 1.0 if t.side == "BUY" else -1.0
            s = (px["bid"] if d > 0 else px["ask"]).loc[t.entry_time : t.exit_time - pd.Timedelta(minutes=5)]
            if len(s) < 2:
                continue
            mark = (s.values - t.entry_price) * d * UNITS / t.initial_risk_usd
            age = (s.index - t.entry_time).total_seconds().values / 3600
            out.append(dict(era=era, final=float(t.net_r), mark=mark, age=age))
    return out


def crossings(mark: np.ndarray, band: float) -> np.ndarray:
    state, n, out = 0, 0, np.empty(len(mark), dtype=int)
    for i, m in enumerate(mark):
        lo, hi = (m < 0, m > 0) if band == 0 else (m <= -band, m >= band)
        new = 1 if hi else (-1 if lo else state)
        if state and new != state:
            n += 1
        state = new
        out[i] = n
    return out


def auc(score: np.ndarray, label: np.ndarray) -> float:
    pos, neg = score[label], score[~label]
    if not len(pos) or not len(neg):
        return np.nan
    r = pd.Series(np.r_[pos, neg]).rank().values
    return (r[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def part_a(paths: list[dict]) -> pd.DataFrame:
    rows, buckets = [], []
    for band in BANDS:
        for age in AGES:
            snap = []
            for p in paths:
                k = np.searchsorted(p["age"], age, side="right") - 1
                if k < 0 or p["age"][-1] < age:
                    continue
                snap.append((crossings(p["mark"][: k + 1], band)[-1], p["mark"][k], p["final"], p["era"]))
            if not snap:
                continue
            c, m, f, e = (np.array(x) for x in zip(*snap))
            lab = f < 0
            boots = [auc(c[i], lab[i]) for i in (RNG.integers(0, len(c), len(c)) for _ in range(1000))]
            rows.append(dict(band=band, age_h=age, trades=len(c), loss_rate=lab.mean(),
                             auc_loss=auc(c, lab), auc_lo=np.nanpercentile(boots, 2.5), auc_hi=np.nanpercentile(boots, 97.5),
                             auc_2015_2019=auc(c[e == "eurusd_2015_2019"], lab[e == "eurusd_2015_2019"]),
                             auc_2019_2026=auc(c[e == "eurusd_2019_2026"], lab[e == "eurusd_2019_2026"])))
            bucket = pd.cut(c, [-1, 0, 2, 5, 10, 1e9], labels=["0", "1-2", "3-5", "6-10", "11+"])
            for b, g in pd.DataFrame(dict(b=bucket, m=m, f=f)).groupby("b", observed=True):
                buckets.append(dict(band=band, age_h=age, crossings=b, trades=len(g), loss_rate=(g.f < 0).mean(),
                                    mean_mark=g.m.mean(), mean_final=g.f.mean(), mean_remaining=(g.f - g.m).mean()))
    pd.DataFrame(buckets).to_csv(OUT / "buckets.csv", index=False)
    return pd.DataFrame(rows), pd.DataFrame(buckets)


def part_b(paths: list[dict]) -> pd.DataFrame:
    ages = np.concatenate([p["age"] for p in paths])
    marks = np.concatenate([p["mark"] for p in paths])
    finals = np.concatenate([np.full(len(p["age"]), p["final"]) for p in paths])
    rows = []
    for band in BANDS:
        cr = [crossings(p["mark"], band) for p in paths]
        for n in NS:
            delta, fired_age, eras = [], [], []
            for p, c in zip(paths, cr):
                hit = np.flatnonzero(c >= n)
                if len(hit):
                    i = hit[0]
                    delta.append(p["mark"][i] - p["final"])
                    fired_age.append(p["age"][i])
                    eras.append(p["era"])
            delta, eras = np.array(delta), np.array(eras)
            if not len(delta):
                continue
            boot = [delta[RNG.integers(0, len(delta), len(delta))].sum() for _ in range(2000)]
            pools = [np.flatnonzero((ages >= a * 0.75) & (ages <= a * 1.25)) for a in fired_age]
            placebo = np.array([sum(marks[q] - finals[q] for q in (pl[RNG.integers(len(pl))] for pl in pools if len(pl))) for _ in range(500)])
            rows.append(dict(band=band, n=n, fired=len(delta), of=len(paths), delta_total=delta.sum(),
                             ci_lo=np.percentile(boot, 2.5), ci_hi=np.percentile(boot, 97.5),
                             placebo_mean=placebo.mean(), beats_placebo_pct=(placebo < delta.sum()).mean() * 100,
                             d_2015_2019=delta[eras == "eurusd_2015_2019"].sum(), d_2019_2026=delta[eras == "eurusd_2019_2026"].sum()))
    return pd.DataFrame(rows)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    paths = load_paths()
    print(f"trades={len(paths)} net_r={sum(p['final'] for p in paths):.1f}")
    a, buckets = part_a(paths)
    a.to_csv(OUT / "information.csv", index=False)
    with pd.option_context("display.width", 250):
        print("\nA. does crossing count separate trades that end at a loss? (AUC 0.5 = no info)")
        print(a.round(3).to_string(index=False))
        print("\nA. buckets, band 0.1R")
        print(buckets[buckets.band == 0.1].round(3).to_string(index=False))
        b = part_b(paths)
        b.to_csv(OUT / "exit_rule.csv", index=False)
        print("\nB. exit at the N-th entry crossing vs production exit (R)")
        print(b.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
