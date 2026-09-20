"""Flow features that cancel the stale stock: for each hourly snapshot t, take the price band
+/-200 pips around price(t-24h), and measure the change between t-24h and t of long and short
position mass inside that FIXED band (positions are only opened near the current price, so the
change is net new entries minus closures near price over the day, as % of all positions).
  net_flow_24h   = d(long mass in band) - d(short mass in band)      (positive = net long building)
  gross_flow_24h = d(long) + d(short)                                (participation building / draining)
  dilution_24h   = -dlog(mass beyond +/-300 pips of current price)   (relative growth of the position count)
Tests: (1) unconditional vs forward 1/5/20-day EUR/USD returns, non-overlapping; (2) within P1/P2 trades:
cumulative net flow in the trade direction since entry vs remaining favourable excursion and final class.
"""
from __future__ import annotations
import sys
import numpy as np, pandas as pd
from scipy import stats
from research.fx_lab.data import bars
ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]; B = ROOT / "artifacts" / "oanda_books"; PIP = 1e-4
ps = pd.read_csv(B / "EUR_USD_positionBook_h60_summary.csv.gz"); ps["time"] = pd.to_datetime(ps.time, utc=True); ps = ps.drop_duplicates("time").set_index("time").sort_index()
pbk = pd.read_csv(B / "EUR_USD_positionBook_h60_buckets.csv.gz"); pbk["time"] = pd.to_datetime(pbk.time, utc=True)
pg = {t: (g.bucket_price.values + 0.00025, g.long_pct.values, g.short_pct.values) for t, g in pbk.groupby("time")}
rows = []
for t in ps.index:
    t0 = t - pd.Timedelta(hours=24)
    if t0 not in pg or t not in pg: continue
    p0 = ps.loc[t0].price; lo, hi = p0 - 200 * PIP, p0 + 200 * PIP
    c0, l0, s0 = pg[t0]; c1, l1, s1 = pg[t]
    m0 = (c0 >= lo) & (c0 <= hi); m1 = (c1 >= lo) & (c1 <= hi)
    # require the band to be inside the stored window at t as well (price moved < 100 pips)
    if abs(ps.loc[t].price - p0) > 100 * PIP: continue
    dl, dsh = l1[m1].sum() - l0[m0].sum(), s1[m1].sum() - s0[m0].sum()
    far0 = 100 - (l0.sum() + s0.sum()); far1 = 100 - (l1.sum() + s1.sum())
    rows.append(dict(time=t, net_flow_24h=dl - dsh, gross_flow_24h=dl + dsh, dilution_24h=-np.log(max(far1, 1e-6) / max(far0, 1e-6)), dprice_pips=(ps.loc[t].price - p0) / PIP))
F = pd.DataFrame(rows).set_index("time"); F.to_csv(B / "flow_features_hourly.csv.gz")
print("flow rows", len(F)); print(F.describe().round(3).to_string())
print("corr(net_flow_24h, same-day price change pips):", round(stats.spearmanr(F.net_flow_24h, F.dprice_pips)[0], 3), " corr(gross_flow, |dprice|):", round(stats.spearmanr(F.gross_flow_24h, F.dprice_pips.abs())[0], 3))
h1 = bars("EUR_USD", "H1"); op = h1.mid_o
pos = op.index.searchsorted(F.index + pd.Timedelta(minutes=5)); ok = pos < len(op) - 500; F = F[ok]; pos = pos[ok]
for d_ in (1, 5, 20): F[f"fwd{d_}d"] = (op.values[pos + 24 * d_] - op.values[pos]) / PIP
print("\n(1) unconditional, snapshots at 21:00 UTC only (one per day), non-overlapping by horizon:")
D = F[F.index.hour == 21]
for f in ("net_flow_24h", "gross_flow_24h", "dilution_24h"):
    for d_ in (1, 5, 20):
        x = D[[f, f"fwd{d_}d"]].dropna(); ps_ = [stats.spearmanr(x[f].iloc[o::d_], x[f"fwd{d_}d"].iloc[o::d_])[1] for o in range(d_)]
        rho = stats.spearmanr(x[f], x[f"fwd{d_}d"])[0]
        for wn, (a, b) in (("design", ("2017", "2020")), ("valid", ("2021", "2026"))):
            y = x.loc[a:b]; r2 = stats.spearmanr(y[f], y[f"fwd{d_}d"])[0]
            print(f"  {f:15s} fwd {d_:2d}d {wn}: rho {r2:+.3f} (n {len(y)})", end=" | ")
        print(f"all: rho {rho:+.3f} median non-overlap p {np.median(ps_):.3f}")
# (2) within P1/P2 trades: cumulative signed net flow since entry at daily checkpoints
cohort = pd.read_csv(sys.argv[1]); cohort["entry_time"] = pd.to_datetime(cohort.entry_time, utc=True); cohort["exit_time"] = pd.to_datetime(cohort.exit_time, utc=True)
cohort = cohort[cohort.entry_time >= "2017-06-02"].reset_index(drop=True)
rows = []
for r in cohort.itertuples():
    side = 1 if r.profile == 1 else -1; risk = r.initial_risk_usd / 1000.0
    seg = h1.loc[r.entry_time: r.exit_time]
    if len(seg) < 25: continue
    fav = seg.mid_h if side > 0 else seg.mid_l
    for i in range(24, len(seg), 24):
        t = seg.index[i]; k = F.index[F.index.searchsorted(t - pd.Timedelta(minutes=3), side="right") - 1]
        if (t - k) > pd.Timedelta(hours=3): continue
        # cumulative flow since entry: sum of the non-overlapping 24h flows at entry+24h, +48h, ...
        ks = [F.index[F.index.searchsorted(seg.index[j] - pd.Timedelta(minutes=3), side="right") - 1] for j in range(24, i + 1, 24)]
        ks = [kk for kk in ks if kk in F.index]
        if not ks: continue
        cum_net = side * F.loc[ks, "net_flow_24h"].sum(); cum_gross = F.loc[ks, "gross_flow_24h"].sum(); last_net = side * F.loc[ks[-1], "net_flow_24h"]
        price = seg.mid_o.iloc[i]; cur_r = side * (price - r.entry_price) / risk
        rem = side * ((fav.iloc[i:].max() if side > 0 else fav.iloc[i:].min()) - price) / risk
        rows.append(dict(trade=r.Index, day=i // 24, cur_r=cur_r, rem_fav=rem, final_r=r.net_r, cum_net=cum_net, cum_gross=cum_gross, last_net=last_net, dil=F.loc[ks[-1], "dilution_24h"]))
T = pd.DataFrame(rows); T["cls"] = np.where(T.final_r >= 3, "big", np.where(T.final_r > 0, "win", "loss"))
print(f"\n(2) within-trade daily checkpoints: {len(T)} from {T.trade.nunique()} trades; big-trend trades {T[T.cls=='big'].trade.nunique()}")
print("mean cumulative signed net flow (our direction) and gross flow by class and day:")
print(T.groupby(["day", "cls"])[["cum_net", "cum_gross", "last_net"]].mean().unstack("cls").round(3).head(5).to_string())
d = T[T.cur_r >= 0.5]; rng = np.random.default_rng(0); trades = d.trade.unique()
for f in ("cum_net", "last_net", "cum_gross", "dil"):
    rho = stats.spearmanr(d[f], d.rem_fav)[0]; bs = []
    for _ in range(300):
        samp = rng.choice(trades, len(trades), replace=True); x = pd.concat([d[d.trade == tt] for tt in samp]); bs.append(stats.spearmanr(x[f], x.rem_fav)[0])
    print(f"  {f:10s} vs remaining favourable R (checkpoints at >= +0.5R): rho {rho:+.3f} CI [{np.percentile(bs,2.5):+.3f}, {np.percentile(bs,97.5):+.3f}] n {len(d)} trades {len(trades)}")
g = T[T.cur_r >= 1]
for f in ("cum_net", "last_net", "cum_gross"):
    hi_ = g[f] >= g[f].median(); a, b = g[hi_], g[~hi_]; ta, tb = a.groupby("trade").rem_fav.mean(), b.groupby("trade").rem_fav.mean()
    print(f"  governor at >= +1R, {f:10s}: high half rem_fav {a.rem_fav.mean():+.2f}R final {a.final_r.mean():+.2f}R | low half {b.rem_fav.mean():+.2f}R final {b.final_r.mean():+.2f}R | trade-level t {(ta.mean()-tb.mean())/np.sqrt(ta.var()/len(ta)+tb.var()/len(tb)):+.2f}")
