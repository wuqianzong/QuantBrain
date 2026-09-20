"""Within-trade event study: does OANDA client behaviour after OUR entry separate P1/P2 trades that become
big trends from those that fade?  Cohort: baseline P1/P2 trades entered >= 2017-06-01 (hourly books exist).
Checkpoints: every hour after entry while the trade is open (books published before the checkpoint).
Signed in trade direction (long: our side = long clients; short: our side = short clients).
Features (relative to the entry-time snapshot where marked D):
  F1 crowd_join        D share of positions on our side
  F2 trapped_opp       D share of opposite-side positions that are under water (opposite entries on the wrong side of price)
  F3 fuel_minus_wall   pending stops ahead (within 50p, our direction) - pending limits ahead, / total pending
  F4 protection_behind pending stops behind price within 50p / total pending
  F5 fresh_share       share of positions entered within +/-50p of current price (recent joiners)
Targets: rem_fav = max favourable excursion from checkpoint to exit (R); final class big (>=3R) / win / loss.
"""
from __future__ import annotations
import sys
import numpy as np, pandas as pd
from scipy import stats
from research.fx_lab.data import bars
ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]; B = ROOT / "artifacts" / "oanda_books"; PIP = 1e-4

def load(book):
    s = pd.read_csv(B / f"EUR_USD_{book}_h60_summary.csv.gz"); s["time"] = pd.to_datetime(s.time, utc=True); s = s.drop_duplicates("time").set_index("time").sort_index()
    b = pd.read_csv(B / f"EUR_USD_{book}_h60_buckets.csv.gz"); b["time"] = pd.to_datetime(b.time, utc=True)
    return s, b

ps, pbk = load("positionBook"); os_, obk = load("orderBook")
pg = {t: g for t, g in pbk.groupby("time")}; og = {t: g for t, g in obk.groupby("time")}

def feats(t, side, price):
    """side +1 long / -1 short; price = current mid. Uses the last snapshot published <= t - 3 min."""
    k = ps.index[ps.index.searchsorted(t - pd.Timedelta(minutes=3), side="right") - 1]
    if k not in pg or k not in og or (t - k) > pd.Timedelta(hours=3): return None
    p, o = pg[k], og[k]; sp, so = ps.loc[k], os_.loc[k]
    dp = (p.bucket_price.values + 0.00025 - price) / PIP * side     # >0 = ahead of price in our direction
    do = (o.bucket_price.values + 0.00025 - price) / PIP * side
    our_col, opp_col = ("long_pct", "short_pct") if side > 0 else ("short_pct", "long_pct")
    tot_p = sp.long_total + sp.short_total; tot_o = so.long_total + so.short_total
    our_share = (sp.long_total if side > 0 else sp.short_total) / tot_p
    # opposite-side positions under water: for our long, shorts entered BELOW price (dp<0); for our short, longs entered above (dp<0 after signing)
    trapped = p[opp_col].values[dp < 0].sum() / tot_p
    fuel = o[our_col].values[(do > 0) & (do <= 50)].sum() / tot_o          # our-direction pending orders ahead = stops (buy-stops above for longs)
    wall = o[opp_col].values[(do > 0) & (do <= 50)].sum() / tot_o          # opposite pending ahead = limits
    behind = o[opp_col].values[(do < 0) & (do >= -50)].sum() / tot_o       # opposite pending behind = stops of our side (sell-stops below for longs)
    fresh = (p.long_pct.values + p.short_pct.values)[np.abs(dp) <= 50].sum() / tot_p
    return dict(our_share=our_share, trapped=trapped, fuel_minus_wall=fuel - wall, protection_behind=behind, fresh=fresh)

cohort = pd.read_csv(sys.argv[1]); cohort["entry_time"] = pd.to_datetime(cohort.entry_time, utc=True); cohort["exit_time"] = pd.to_datetime(cohort.exit_time, utc=True)
cohort = cohort[cohort.entry_time >= "2017-06-01"].reset_index(drop=True)
h1 = bars("EUR_USD", "H1")
rows = []
for r in cohort.itertuples():
    side = 1 if r.profile == 1 else -1; risk = r.initial_risk_usd / 1000.0
    f0 = feats(r.entry_time, side, r.entry_price)
    if f0 is None: continue
    seg = h1.loc[r.entry_time: r.exit_time]
    if len(seg) < 2: continue
    fav_path = (seg.mid_h if side > 0 else seg.mid_l)
    for i, (t, bar) in enumerate(seg.iloc[1:].iterrows(), 1):
        if i % 1 != 0: continue
        price = bar.mid_o; cur_r = side * (price - r.entry_price) / risk
        f = feats(t, side, price)
        if f is None: continue
        future = fav_path.iloc[i:]
        rem_fav = side * (future.max() - price) / risk if side > 0 else side * (future.min() - price) / risk
        rows.append(dict(trade=r.Index, profile=r.profile, hour=i, cur_r=cur_r, rem_fav=rem_fav, final_r=r.net_r,
                         crowd_join=f["our_share"] - f0["our_share"], trapped_opp=f["trapped"] - f0["trapped"], fuel_minus_wall=f["fuel_minus_wall"],
                         protection_behind=f["protection_behind"], fresh_share=f["fresh"], fresh_change=f["fresh"] - f0["fresh"]))
D = pd.DataFrame(rows); D["cls"] = np.where(D.final_r >= 3, "big", np.where(D.final_r > 0, "win", "loss"))
D.to_csv(B / "trade_governor_checkpoints.csv", index=False)
print(f"trades {D.trade.nunique()} checkpoints {len(D)}; classes (trades): {D.groupby('trade').cls.first().value_counts().to_dict()}")
feats_ = ["crowd_join", "trapped_opp", "fuel_minus_wall", "protection_behind", "fresh_share", "fresh_change"]
print("\n1) mean feature by class at selected hours after entry:")
for h in (4, 12, 24, 48, 96):
    d = D[D.hour == h]
    if len(d) < 20: continue
    print(f"  hour {h:3d} (n big {int((d.cls=='big').sum())}, win {int((d.cls=='win').sum())}, loss {int((d.cls=='loss').sum())}):")
    print("    " + d.groupby("cls")[feats_].mean().round(4).to_string().replace("\n", "\n    "))
print("\n2) pooled checkpoint Spearman(feature, remaining favourable excursion R) with trade-clustered bootstrap (95% CI), checkpoints with cur_r >= 0.5:")
d = D[D.cur_r >= 0.5]
rng = np.random.default_rng(0); trades = d.trade.unique()
for f in feats_:
    rho = stats.spearmanr(d[f], d.rem_fav)[0]; bs = []
    for _ in range(300):
        samp = rng.choice(trades, len(trades), replace=True); x = pd.concat([d[d.trade == t] for t in samp]); bs.append(stats.spearmanr(x[f], x.rem_fav)[0])
    lo, hi = np.percentile(bs, [2.5, 97.5]); print(f"  {f:18s} rho {rho:+.3f}  CI [{lo:+.3f}, {hi:+.3f}]  n_checkpoints {len(d)} n_trades {len(trades)}")
print("\n3) governor test at H4 boundaries with cur_r >= 1: split each feature at its median; realised remaining favourable excursion and final R by half:")
g = D[(D.cur_r >= 1) & (D.hour % 4 == 0)]
for f in feats_:
    hi_ = g[f] >= g[f].median()
    a, b = g[hi_], g[~hi_]
    # cluster-robust t via trade means
    ta = a.groupby("trade").rem_fav.mean(); tb = b.groupby("trade").rem_fav.mean()
    t = (ta.mean() - tb.mean()) / np.sqrt(ta.var() / len(ta) + tb.var() / len(tb))
    print(f"  {f:18s} high half: rem_fav {a.rem_fav.mean():+.2f}R final {a.final_r.mean():+.2f}R (n {len(a)}) | low half: rem_fav {b.rem_fav.mean():+.2f}R final {b.final_r.mean():+.2f}R (n {len(b)}) | trade-level t {t:+.2f}")
