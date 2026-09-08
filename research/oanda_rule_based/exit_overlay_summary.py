"""Summarize the exit-overlay study: python -m research.oanda_rule_based.exit_overlay_summary"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

S = Path(__file__).resolve().parents[2] / "artifacts" / "oanda_rule_based_oos" / "reports" / "exit_overlay_study"
rows = [json.loads(p.read_text()) for p in S.glob("*.json")]
df = pd.DataFrame(rows)
order = ["baseline", "mql_integer_bar_division", "entry_only_fixed", "never_loosen", "initial_stop_cap", "time_stop_12h4", "breakeven_2r",
         "trail_2atr_from_3r", "giveback_50_from_6r", "protective_combo"]
ds_order = ["eurusd_2020_2025", "eurusd_2015_2019", "gbpusd_2020_2025", "audusd_2020_2025"]
df = df[df.variant.isin(order)].copy()
df["variant"] = pd.Categorical(df.variant, order)
df["dataset"] = pd.Categorical(df.dataset, ds_order)
df = df.sort_values(["dataset", "variant"])
for ds, g in df.groupby("dataset", observed=True):
    print(f"\n=== {ds} ===")
    base = g[g.variant == "baseline"].iloc[0]
    for _, m in g.iterrows():
        print(f"{m.variant:22s} n {m.trades:4d} PF {m.pf:.3f} netR {m.net_r:+7.1f} ({m.net_r-base.net_r:+6.1f} vs base) meanR {m.mean_r:+.3f} t {m.t_stat:+.2f} maxDD_R {m.max_dd_r:5.1f} hrs {m.avg_hours:5.0f}")
# selection on in-sample only
ins = df[df.dataset == "eurusd_2020_2025"].copy()
ins = ins[ins.variant != "entry_only_fixed"]
best = ins.sort_values(["net_r", "max_dd_r"], ascending=[False, True]).iloc[0]
print(f"\nSELECTED on 2020-2025 by net R: {best.variant} (netR {best.net_r:+.1f} vs baseline {ins[ins.variant=='baseline'].net_r.iloc[0]:+.1f})")
oos = df[(df.dataset != "eurusd_2020_2025")]
piv = oos.pivot_table(index="variant", columns="dataset", values="net_r", observed=True)
base = piv.loc["baseline"]
print("\nOut-of-sample net R difference vs baseline (positive = overlay helped):")
print((piv - base).round(1).to_string())
print("\nOut-of-sample PF:")
print(oos.pivot_table(index="variant", columns="dataset", values="pf", observed=True).round(3).to_string())
# paired per-trade comparison for the selected variant where trade sequences align (same entries)
for ds in ds_order:
    try:
        b = pd.read_csv(S / f"baseline_{ds}.csv.gz", parse_dates=["entry_time"])
        v = pd.read_csv(S / f"{best.variant}_{ds}.csv.gz", parse_dates=["entry_time"])
    except FileNotFoundError:
        continue
    m = b.merge(v, on="entry_time", suffixes=("_b", "_v"))
    d = (m.net_r_v - m.net_r_b)
    print(f"{ds}: matched entries {len(m)}/{len(b)}; paired mean diff {d.mean():+.3f} R, sd {d.std(ddof=1):.3f}, t {d.mean()/d.std(ddof=1)*np.sqrt(len(d)):+.2f}, changed trades {(d.abs()>1e-9).sum()}")
