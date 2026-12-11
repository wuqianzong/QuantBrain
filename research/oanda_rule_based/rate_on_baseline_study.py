"""Do ECB/Fed policy-rate features filter the current P1/P2 entries?

Unlike the blocked-cohort study, this uses the production P1/P2 trade ledger
(admitted trades only) and asks whether a rate condition at entry separates the
winners from the losers.  P1 and P2 are analysed separately because rate
direction should affect longs and shorts in opposite ways.

Features are computed causally at the entry timestamp by the same function used
in `rate_gate_study` (no future rate changes).

Run:
    python3 -m research.oanda_rule_based.rate_on_baseline_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.rate_gate_study import ECB, FED, features_at, series

OUT = ROOT / "artifacts/oanda_rule_based/rate_gate"
LEDGER = ROOT / "artifacts/oanda_rule_based/di_session/baseline.csv.gz"
WINDOWS = {"discovery": ("2015-04-01", "2021-01-01"),
           "validation": ("2021-01-01", "2024-01-01"),
           "untouched": ("2024-01-01", "2026-09-04")}
FEATURES = ["eur", "usd", "diff", "diff_90d", "eur_dir", "usd_dir", "eur_days",
            "usd_days", "eur_speed", "usd_speed", "eur_accel", "usd_accel", "policy_gap"]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    eur, usd = series(ECB), series(FED)
    led = pd.read_csv(LEDGER, parse_dates=["entry_time"])
    led["entry_time"] = pd.to_datetime(led["entry_time"], utc=True)
    rows = []
    for _, t in led.iterrows():
        f = features_at(t.entry_time, eur, usd)
        f.update({"profile": int(t.profile), "net_r": float(t.net_r),
                  "time": t.entry_time, "win": int(t.net_r > 0)})
        rows.append(f)
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "baseline_rate_features.csv.gz", index=False)

    print("=== tercile mean R by profile and feature (pooled) ===")
    out = []
    for prof in (1, 2):
        g = d[d.profile == prof]
        for feat in FEATURES:
            x = g[feat].to_numpy(float); y = g.net_r.to_numpy(float)
            ok = np.isfinite(x)
            if ok.sum() < 60:
                continue
            q = pd.Series(x[ok]).quantile([1 / 3, 2 / 3]).to_numpy()
            lo = y[ok][x[ok] <= q[0]]; mid = y[ok][(x[ok] > q[0]) & (x[ok] < q[1])]; hi = y[ok][x[ok] >= q[1]]
            rho = stats.spearmanr(x[ok], y[ok]).statistic
            out.append({"profile": prof, "feature": feat, "n": int(ok.sum()),
                        "lo_meanR": round(float(lo.mean()), 3) if len(lo) else None,
                        "mid_meanR": round(float(mid.mean()), 3) if len(mid) else None,
                        "hi_meanR": round(float(hi.mean()), 3) if len(hi) else None,
                        "hi_minus_lo": round(float(hi.mean() - lo.mean()), 3) if len(lo) and len(hi) else None,
                        "spearman": round(float(rho), 3)})
    table = pd.DataFrame(out).sort_values(["profile", "hi_minus_lo"], ascending=[True, False])
    print(table.to_string(index=False))
    table.to_csv(OUT / "baseline_rate_screen.csv", index=False)

    print("\n=== per-window: mean R in top vs bottom tercile ===")
    for prof in (1, 2):
        print(f"\n--- profile {prof} ---")
        for feat in ("policy_gap", "eur_dir", "usd_dir", "diff", "diff_90d", "eur_accel"):
            line = []
            for w, (s, e) in WINDOWS.items():
                g = d[(d.profile == prof) & (d.time >= s) & (d.time < e)]
                x = g[feat].to_numpy(float); y = g.net_r.to_numpy(float)
                ok = np.isfinite(x)
                if ok.sum() < 40:
                    line.append(f"{w} n/a")
                    continue
                q = pd.Series(x[ok]).quantile([1 / 3, 2 / 3]).to_numpy()
                lo = y[ok][x[ok] <= q[0]]; hi = y[ok][x[ok] >= q[1]]
                line.append(f"{w} {hi.mean():+.2f}/{lo.mean():+.2f}")
            print(f"  {feat:12s} " + " | ".join(line))

    print("\n=== current rate context ===")
    print(features_at(pd.Timestamp("2026-12-08", tz="UTC"), eur, usd))
    (OUT / "baseline_rate_summary.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
