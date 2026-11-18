"""s03 calendar confirmation on six pairs (decision D-012). Development data only.

Run:  python -m research.p5_ml.s03_calendar_confirm
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.s03_eurusd_screen import build_events, calendar_features

OUT = ART / "p5_ml/s03_calendar_confirm"
PAIRS = ["GBP_USD", "USD_JPY", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF"]
FEATURES = ["A1_news_in_bar", "A3_hours_to_next_high", "A4_surprise_signed"]
EURUSD_SIGN = {"A1_news_in_bar": -1, "A3_hours_to_next_high": 1, "A4_surprise_signed": 1}
MIDPOINT = "2019-09"
SEED = 42
Q = (0.85, 99.15)   # 98.3% two-sided (Bonferroni over 3 features)


def effect(name, x, y):
    if name == "A1_news_in_bar":
        return y[x == 1].mean() - y[x == 0].mean() if (x == 1).any() and (x == 0).any() else np.nan
    return spearmanr(x, y).statistic


def block_ci(name, x, y, months, rng, draws=2000):
    um = np.unique(months)
    groups = {m: np.flatnonzero(months == m) for m in um}
    vals = []
    for _ in range(draws):
        ix = np.concatenate([groups[m] for m in rng.choice(um, len(um))])
        v = effect(name, x[ix], y[ix])
        if np.isfinite(v):
            vals.append(v)
    return [round(float(np.percentile(vals, Q[0])), 4), round(float(np.percentile(vals, Q[1])), 4)]


def transform(df):
    out = df.copy()
    out["A3_hours_to_next_high"] = np.log1p(df["A3_hours_to_next_high"])
    a4 = df["A4_surprise_signed"].to_numpy(float)
    lo, hi = np.percentile(a4, (1, 99))
    a4 = np.clip(a4, lo, hi)
    out["A4_surprise_signed"] = np.sign(a4) * np.log1p(np.abs(a4))
    return out, [float(lo), float(hi)]


def main() -> None:
    rng = np.random.default_rng(SEED)
    frames, frames_no_usd, inputs = [], [], {}
    for p in PAIRS:
        base, quote = p.split("_")
        raw = ART / f"oanda_profile5_{p.replace('_', '').lower()}/raw"
        inputs[p] = {s: sha(raw / f"m15_{s}.csv.gz") for s in ("bid", "ask")}
        ev = build_events(raw)
        cal = calendar_features(ev, base, quote)
        cal_nu = calendar_features(ev, "NONE" if base == "USD" else base, "NONE" if quote == "USD" else quote)
        keep = ["t", "month", "mid_h3", "mid_h12", "mid_h24", "net_h12"]
        frames.append(pd.concat([ev[keep], cal[FEATURES]], axis=1).assign(pair=p))
        frames_no_usd.append(pd.concat([ev[keep], cal_nu[FEATURES]], axis=1).assign(pair=p))
        print(f"{p}: {len(ev)} events", flush=True)
    raw_df = pd.concat(frames, ignore_index=True)
    df, a4_bounds = transform(raw_df)
    df_nu, _ = transform(pd.concat(frames_no_usd, ignore_index=True))
    y, months, pairs = df["mid_h12"].to_numpy(), df["month"].to_numpy(), df["pair"].to_numpy()
    half = months < MIDPOINT

    report = {"study": "s03_calendar_confirm (D-012)", "seed": SEED, "ci_level": "98.3%", "inputs": inputs,
              "calendar_sha": sha(ART / "p5_ml/s02_data/calendar_clean.csv.gz"), "events": int(len(df)),
              "a4_winsor_bounds": a4_bounds, "features": {}}
    for f in FEATURES:
        x = df[f].to_numpy(float)
        pooled = effect(f, x, y)
        ci = block_ci(f, x, y, months, rng)
        per_pair = {p: round(float(effect(f, x[pairs == p], y[pairs == p])), 4) for p in PAIRS}
        halves = [round(float(effect(f, x[half], y[half])), 4), round(float(effect(f, x[~half], y[~half])), 4)]
        sgn = EURUSD_SIGN[f]
        crit = {"1_pooled_sign_and_ci": bool(np.sign(pooled) == sgn and (ci[0] > 0 if sgn > 0 else ci[1] < 0)),
                "2_sign_in_4_of_6": sum(np.sign(v) == sgn for v in per_pair.values()) >= 4,
                "3_both_halves": all(np.sign(h) == sgn for h in halves)}
        xn = df_nu[f].to_numpy(float)
        entry = {"pooled": round(float(pooled), 4), "ci98_3": ci, "per_pair": per_pair, "halves": halves,
                 "criteria": crit, "confirmed": all(crit.values()),
                 "excluding_usd_events": {"pooled": round(float(effect(f, xn, y)), 4),
                                          "ci98_3": block_ci(f, xn, y, months, rng)}}
        if f == "A1_news_in_bar":
            entry["share_news"] = round(float(x.mean()), 4)
            entry["by_pair"] = {p: {"n_news": int(((pairs == p) & (x == 1)).sum()),
                                    "mid12_no_news": round(float(y[(pairs == p) & (x == 0)].mean()), 4),
                                    "mid12_news": round(float(y[(pairs == p) & (x == 1)].mean()), 4),
                                    "net12_no_news": round(float(df["net_h12"].to_numpy()[(pairs == p) & (x == 0)].mean()), 4),
                                    "net12_news": round(float(df["net_h12"].to_numpy()[(pairs == p) & (x == 1)].mean()), 4)}
                                for p in PAIRS}
            entry["pooled_mid_h3_h12_h24"] = {k: [round(float(df[c].to_numpy()[x == k].mean()), 4) for c in ("mid_h3", "mid_h12", "mid_h24")]
                                              for k in (0, 1)}
            entry["pooled_net12"] = {k: round(float(df["net_h12"].to_numpy()[x == k].mean()), 4) for k in (0, 1)}
        report["features"][f] = entry
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, default=str))

    print(f"\n6 pairs, {len(df)} F0 development events; outcome mid fade move at 12 bars (ATR); CI 98.3%")
    for f, e in report["features"].items():
        print(f"\n{f}: pooled {e['pooled']:+.4f} CI {e['ci98_3']} halves {e['halves']} -> {'CONFIRMED' if e['confirmed'] else 'not confirmed'} {e['criteria']}")
        print(f"   per pair {e['per_pair']}")
        print(f"   excluding USD events: {e['excluding_usd_events']}")
    a1 = report["features"]["A1_news_in_bar"]
    print(f"\nA1 share of events with news {a1['share_news']}; pooled mid h3/h12/h24 no-news {a1['pooled_mid_h3_h12_h24'][0]} news {a1['pooled_mid_h3_h12_h24'][1]}")
    print(f"   pooled net R12: no news {a1['pooled_net12'][0]:+.4f}  news {a1['pooled_net12'][1]:+.4f}")
    for p, v in a1["by_pair"].items():
        print(f"   {p}: n_news {v['n_news']:>4}  mid12 no-news {v['mid12_no_news']:+.3f} news {v['mid12_news']:+.3f} | net12 no-news {v['net12_no_news']:+.3f} news {v['net12_news']:+.3f}")
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
