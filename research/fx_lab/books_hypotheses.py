"""Five pre-declared positioning hypotheses on EUR/USD hourly book snapshots (2017-06..2026-09).
Features at snapshot k (available live ~2 min after k); forward returns from the next H1 open after k+2min.
H1 stop_imbalance_30   (buy-stops within 30p above - sell-stops within 30p below) / total pending   [magnet: +]
H2 cascade_50          (longs opened within 50p above price - shorts opened within 50p below) / total positions [predicts -]
H3 crowd vs trend      trend = sign(P - P[20 trading days ago]); crowd z = 30-day z of long_share; groups compared
H4 flow_24h            long_share(k) - long_share(k-24h)                                            [contrarian: -]
H5 limit_wall_20       (sell-limits within 20p above - buy-limits within 20p below) / total pending  [fade: -]
Design 2017-06..2020-12, validation 2021-01..2026-09. Spearman with non-overlapping subsample median p.
Bonferroni: 4 features x 4 horizons = 16 tests -> p < 0.0031 (H3 reported as group means with t).
"""
from __future__ import annotations
import numpy as np, pandas as pd
from scipy import stats
from pathlib import Path
from research.fx_lab.data import bars
ROOT = Path(__file__).resolve().parents[2]; B = ROOT / "artifacts" / "oanda_books"
PIP = 1e-4

def load_summary(book):
    s = pd.read_csv(B / f"EUR_USD_{book}_h60_summary.csv.gz"); s["time"] = pd.to_datetime(s.time, utc=True)
    return s.drop_duplicates("time").set_index("time").sort_index()

def load_buckets(book):
    b = pd.read_csv(B / f"EUR_USD_{book}_h60_buckets.csv.gz"); b["time"] = pd.to_datetime(b.time, utc=True)
    return b

def band_mass(b, price_by_time, lo_p, hi_p, side, col):
    """sum of `col` over buckets whose centre lies in (price+lo_p, price+hi_p] pips."""
    p = price_by_time.reindex(b.time).values
    c = b.bucket_price.values + 0.00025
    d = (c - p) / PIP
    m = (d > lo_p) & (d <= hi_p)
    return b[m].groupby("time")[col].sum()

pb, ob = load_summary("positionBook"), load_summary("orderBook")
bb_o, bb_p = load_buckets("orderBook"), load_buckets("positionBook")
print("snapshots: position", len(pb), "order", len(ob), "| bucket rows", len(bb_o), len(bb_p), flush=True)
F = pd.DataFrame(index=pb.index)
tot_o = (ob.long_total + ob.short_total).reindex(F.index); tot_p = (pb.long_total + pb.short_total)
buy_stops = band_mass(bb_o, ob.price, 0, 30, "above", "long_pct"); sell_stops = band_mass(bb_o, ob.price, -30, 0, "below", "short_pct")
sell_lim = band_mass(bb_o, ob.price, 0, 20, "above", "short_pct"); buy_lim = band_mass(bb_o, ob.price, -20, 0, "below", "long_pct")
uw_long = band_mass(bb_p, pb.price, 0, 50, "above", "long_pct"); uw_short = band_mass(bb_p, pb.price, -50, 0, "below", "short_pct")
F["stop_imbalance_30"] = (buy_stops.reindex(F.index).fillna(0) - sell_stops.reindex(F.index).fillna(0)) / tot_o
F["limit_wall_20"] = (sell_lim.reindex(F.index).fillna(0) - buy_lim.reindex(F.index).fillna(0)) / tot_o
F["cascade_50"] = (uw_long.reindex(F.index).fillna(0) - uw_short.reindex(F.index).fillna(0)) / tot_p
F["flow_24h"] = pb.long_share - pb.long_share.reindex(pb.index - pd.Timedelta(hours=24)).values
roll = pb.long_share.rolling(24 * 30, min_periods=240); F["z_long"] = (pb.long_share - roll.mean()) / roll.std()
h1 = bars("EUR_USD", "H1"); op = h1.mid_o; cl = h1.mid_c
pos = op.index.searchsorted(F.index + pd.Timedelta(minutes=2), side="left"); ok = (pos < len(op) - 130) & (pos > 500)
F = F[ok]; pos = pos[ok]
for hz in (1, 4, 24, 120):
    F[f"fwd_{hz}h"] = (op.values[pos + hz] - op.values[pos]) / PIP
F["trend20d"] = np.sign(cl.values[pos - 1] - cl.values[pos - 1 - 480])
F.to_csv(B / "hypothesis_features_hourly.csv.gz", index=False)
D_W, V_W = ("2017-06-01", "2021-01-01"), ("2021-01-01", "2026-09-05")
rows = []
for wn, (a, b) in (("DESIGN", D_W), ("VALID", V_W)):
    d = F.loc[a:b]
    for f in ("stop_imbalance_30", "cascade_50", "flow_24h", "limit_wall_20"):
        for hz in (1, 4, 24, 120):
            x = d[[f, f"fwd_{hz}h"]].dropna()
            rho_all, _ = stats.spearmanr(x[f], x[f"fwd_{hz}h"]); ps = []
            for off in range(0, hz, max(1, hz // 6)):
                y = x.iloc[off::hz]
                if len(y) >= 30: ps.append(stats.spearmanr(y[f], y[f"fwd_{hz}h"])[1])
            # top/bottom quintile forward mean (pips) for economic size
            q = pd.qcut(x[f].rank(method="first"), 5, labels=False)
            rows.append({"window": wn, "feature": f, "hz": hz, "n": len(x), "spearman": round(rho_all, 4), "p_nonoverlap": round(float(np.median(ps)), 4),
                         "fwd_bottomQ": round(x[f"fwd_{hz}h"][q == 0].mean(), 1), "fwd_topQ": round(x[f"fwd_{hz}h"][q == 4].mean(), 1)})
R = pd.DataFrame(rows); print(R.to_string(index=False)); print("Bonferroni bar p < 0.0031\n")
# H3 crowd vs trend: forward 120h return by (trend, crowd z) group, non-overlapping daily samples at 21:00
for wn, (a, b) in (("DESIGN", D_W), ("VALID", V_W)):
    d = F.loc[a:b]; d = d[d.index.hour == 21].dropna(subset=["z_long", "fwd_120h", "trend20d"])
    d = d.iloc[::5]  # non-overlapping 5-day
    g = {"trend up, crowd short (z<-1)": (d.trend20d > 0) & (d.z_long < -1), "trend up, crowd long (z>1)": (d.trend20d > 0) & (d.z_long > 1),
         "trend down, crowd long (z>1)": (d.trend20d < 0) & (d.z_long > 1), "trend down, crowd short (z<-1)": (d.trend20d < 0) & (d.z_long < -1),
         "trend up, all": d.trend20d > 0, "trend down, all": d.trend20d < 0}
    print(f"H3 {wn} (5-day forward pips, non-overlapping):")
    for k, m in g.items():
        x = d.fwd_120h[m]; print(f"   {k:34s} n {len(x):4d} mean {x.mean():+6.1f} t {x.mean()/x.std()*np.sqrt(len(x)) if len(x)>2 else float('nan'):+.2f}")
