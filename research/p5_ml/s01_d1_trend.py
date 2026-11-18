"""s01 daily time-series trend study (decision D-014): monthly sign-of-return trend on 32 G10 pairs.

Run:  python -m research.p5_ml.s01_d1_trend
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from research.p5_ml.s01_replication import ART, sha
from research.p5_ml.split import TEST_START, require_development

OUT = ART / "p5_ml/s01_d1_trend"
RAW = ART / "oanda_universe_d1/raw"
G10 = {"USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "NOK", "SEK"}
LOOKBACKS = (21, 63, 126, 252)
PRIMARY = 63
SEED = 42
MIDPOINT = "2019-09"
PERIODS = {"primary_2015_2024": ("2015-01", pd.Timestamp(TEST_START)),
           "replication_2005_2014": ("2005-01", pd.Timestamp("2015-01-01", tz="UTC"))}


def read(name, side):
    df = pd.read_csv(RAW / f"{name}_d1_{side}.csv.gz")
    df = df[df["complete"].astype(str).str.lower() == "true"]
    df["time"] = pd.to_datetime(df["time"].str[:19], utc=True)
    return df.set_index("time")[["open", "close"]]


def pair_rows(name):
    b, a = read(name, "bid"), read(name, "ask")
    j = b.join(a, lsuffix="_b", rsuffix="_a", how="inner").sort_index()
    close_t = j.index + pd.Timedelta(days=1)                  # bar close (approx. next 17:00 New York)
    month = np.array(close_t.strftime("%Y-%m"))
    mid = (j["close_b"] + j["close_a"]).to_numpy() / 2
    lr = np.r_[np.nan, np.diff(np.log(mid))]
    sig = pd.Series(lr).rolling(63, min_periods=63).std().to_numpy()
    last_idx = np.flatnonzero(np.r_[month[1:] != month[:-1], True])   # last bar of each month
    rows = []
    for m_i in range(len(last_idx) - 1):
        d, x = last_idx[m_i], last_idx[m_i + 1]
        if d + 1 > x or not np.isfinite(sig[d]) or sig[d] <= 0:
            continue
        scale = sig[d] * mid[d] * np.sqrt(x - d)
        long_R = (j["close_b"].iat[x] - j["open_a"].iat[d + 1]) / scale
        short_R = (j["open_b"].iat[d + 1] - j["close_a"].iat[x]) / scale
        row = {"pair": name, "month": month[d], "decision": close_t[d], "exit": close_t[x],
               "null": (long_R + short_R) / 2, "gross_long": (j["close_b"].iat[x] + j["close_a"].iat[x]
                                                              - j["open_b"].iat[d + 1] - j["open_a"].iat[d + 1]) / 2 / scale}
        for L in LOOKBACKS:
            if d - L < 0:
                row[f"s{L}"] = 0
                continue
            s = np.sign(j["close_b"].iat[d] - j["close_b"].iat[d - L])
            row[f"s{L}"] = int(s)
            row[f"R{L}"] = long_R if s > 0 else short_R if s < 0 else np.nan
        rows.append(row)
    return rows


def block_ci(values, months, rng, draws=2000):
    um = np.unique(months)
    groups = {m: np.flatnonzero(months == m) for m in um}
    out = [values[np.concatenate([groups[m] for m in rng.choice(um, len(um))])].mean() for _ in range(draws)]
    return [round(float(np.percentile(out, 2.5)), 4), round(float(np.percentile(out, 97.5)), 4)]


def evaluate(df, L, rng):
    d = df[df[f"s{L}"] != 0].dropna(subset=[f"R{L}"])
    r, months, pairs = d[f"R{L}"].to_numpy(), d["month"].to_numpy(), d["pair"].to_numpy()
    per_pair = {p: float(r[pairs == p].mean()) for p in np.unique(pairs)}
    port = d.groupby("month")[f"R{L}"].mean()
    halves = [float(r[months < MIDPOINT].mean()), float(r[months >= MIDPOINT].mean())]
    return {"n": int(len(r)), "months": int(len(np.unique(months))), "mean_net_R": round(float(r.mean()), 4),
            "ci95": block_ci(r, months, rng), "excess": round(float(r.mean() - d["null"].mean()), 4),
            "pairs_positive": f"{sum(v > 0 for v in per_pair.values())}/{len(per_pair)}",
            "pairs_positive_n": sum(v > 0 for v in per_pair.values()),
            "halves": [round(h, 4) for h in halves],
            "portfolio_sharpe_ann": round(float(port.mean() / port.std() * np.sqrt(12)), 3),
            "per_pair": {p: round(v, 4) for p, v in per_pair.items()}}


def main() -> None:
    rng = np.random.default_rng(SEED)
    names = sorted(f.name.replace("_d1_bid.csv.gz", "") for f in RAW.glob("*_d1_bid.csv.gz")
                   if set(f.name.replace("_d1_bid.csv.gz", "").split("_")) <= G10)
    inputs = {n: {s: sha(RAW / f"{n}_d1_{s}.csv.gz") for s in ("bid", "ask")} for n in names}
    allrows = pd.DataFrame([r for n in names for r in pair_rows(n)])
    report = {"study": "s01_d1_trend (D-014)", "seed": SEED, "pairs": names, "inputs": inputs, "periods": {}}
    for pname, (start, end) in PERIODS.items():
        df = allrows[(allrows["month"] >= start) & (allrows["exit"] <= end)]
        if pname.startswith("primary"):
            require_development(list(df["decision"]), list(df["exit"]))
        res = {f"L{L}": evaluate(df, L, rng) for L in LOOKBACKS}
        res["null_mean_R"] = round(float(df["null"].mean()), 4)
        res["gross_long_mean"] = round(float(df["gross_long"].mean()), 4)
        report["periods"][pname] = res
    p = report["periods"]["primary_2015_2024"][f"L{PRIMARY}"]
    crit = {"net_ci_above_0": bool(p["mean_net_R"] > 0 and p["ci95"][0] > 0), "pairs_20_of_32": p["pairs_positive_n"] >= 20,
            "both_halves": all(h > 0 for h in p["halves"])}
    report["primary_criteria"], report["passes"] = crit, all(crit.values())
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, default=str))

    print(f"{len(names)} G10 pairs; monthly rebalance; R = return / (63d daily sigma x sqrt(days)); costs at rollover (pessimistic)")
    for pname, res in report["periods"].items():
        print(f"\n{pname}: null (cost) {res['null_mean_R']:+.4f} per pair-month")
        for L in LOOKBACKS:
            e = res[f"L{L}"]
            print(f"  L{L:<4} n {e['n']:>5} months {e['months']:>4}  net R {e['mean_net_R']:+.4f} CI {e['ci95']}  excess {e['excess']:+.4f}  "
                  f"pairs+ {e['pairs_positive']}  halves {e['halves']}  portfolio Sharpe {e['portfolio_sharpe_ann']:+.2f}")
    print(f"\nPRIMARY (L{PRIMARY}, 2015-2024): {'PASS' if report['passes'] else 'fail'} {crit}")
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
