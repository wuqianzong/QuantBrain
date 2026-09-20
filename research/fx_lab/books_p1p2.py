"""Pre-declared tests: does OANDA client positioning add information to P1/P2 entries and exits?
Features at the last snapshot strictly before the decision time (floor20(t) - 20 min, so it is live-available):
  F1 long_share            fraction of open client positions that are long (position book)
  F2 stop_pressure         order book: pending long% within +300 pips above price minus pending short% within
                           -300 pips below price (buy-stops above vs sell-stops below), scaled by total
  F3 underwater_longs      position book: long% above price minus short% below price (losing longs vs losing shorts)
  F4 d_long_share_20m      change in long_share over the previous 20 minutes
Sign convention: features are oriented AGAINST the trade for the contrarian hypothesis, i.e. for P2 shorts the
sign of F1, F3, F4 is flipped (crowd short = crowded against a short). Test: Spearman(feature, R) pooled and per
profile, Bonferroni over 4 features x 3 groups = 12 tests (bar p < 0.0042), plus tercile means.
Exit test: post-exit 24h return (in units of the trade's initial risk, signed in the trade direction) vs the
change in long_share between entry and exit (crowd piled in against the move = fuel left?).
"""
from __future__ import annotations
import sys
import numpy as np, pandas as pd
from scipy import stats
from research.fx_lab.data import bars
ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]
B = ROOT / "artifacts" / "oanda_books"


def floor20(ts):
    ts = ts.tz_convert("UTC"); m = (ts.minute // 20) * 20
    return ts.replace(minute=m, second=0, microsecond=0, nanosecond=0)


def load(book, tag):
    s = pd.read_csv(B / f"EUR_USD_{book}_{tag}_summary.csv.gz"); s["time"] = pd.to_datetime(s.time, utc=True)
    return s.drop_duplicates("time").set_index("time").sort_index()


def features(pb, ob, t):
    """snapshot at floor20(t) - 20min (available live at t)."""
    k = floor20(t) - pd.Timedelta(minutes=20); k0 = k - pd.Timedelta(minutes=20)
    if k not in pb.index or k not in ob.index:
        return None
    p = pb.loc[k]; o = ob.loc[k]
    f = {"long_share": p.long_share,
         "stop_pressure": (o.long_near_above - o.short_near_below) / max(1e-9, o.long_total + o.short_total),
         "underwater_longs": (p.long_above - p.short_below) / max(1e-9, p.long_total + p.short_total),
         "d_long_share_20m": (p.long_share - pb.loc[k0].long_share) if k0 in pb.index else np.nan}
    return f


if __name__ == "__main__":
    cohort = pd.read_csv(sys.argv[1]); cohort["entry_time"] = pd.to_datetime(cohort.entry_time, utc=True); cohort["exit_time"] = pd.to_datetime(cohort.exit_time, utc=True)
    pb, ob = load("positionBook", "events"), load("orderBook", "events")
    rows = []
    h1 = bars("EUR_USD", "H1")
    for r in cohort.itertuples():
        f = features(pb, ob, r.entry_time)
        if f is None: continue
        fx = features(pb, ob, r.exit_time)
        sgn = 1 if r.profile == 1 else -1
        # post-exit 24h return in R, signed in trade direction
        i = h1.index.searchsorted(r.exit_time, side="right"); 
        post = np.nan
        if i + 24 < len(h1):
            post = sgn * (h1.mid_c.iloc[i + 24] - h1.mid_c.iloc[i]) / (r.initial_risk_usd / 1000.0)
        rows.append({"profile": r.profile, "net_r": r.net_r, "entry_time": r.entry_time, **{k: (v * sgn if k != "stop_pressure" else v * sgn) for k, v in f.items()},
                     "long_share_raw": f["long_share"], "post_exit_24h_r": post,
                     "d_long_share_trade": (fx["long_share"] - f["long_share"]) * sgn if fx else np.nan})
    D = pd.DataFrame(rows); print(f"trades with positioning at entry: {len(D)} (P1 {int((D.profile==1).sum())}, P2 {int((D.profile==2).sum())})")
    feats = ["long_share", "stop_pressure", "underwater_longs", "d_long_share_20m"]
    out = []
    for grp, d in (("pooled", D), ("P1", D[D.profile == 1]), ("P2", D[D.profile == 2])):
        for f in feats:
            x = d[[f, "net_r"]].dropna(); rho, p = stats.spearmanr(x[f], x.net_r)
            q = pd.qcut(x[f].rank(method="first"), 3, labels=["lo", "mid", "hi"], duplicates="drop"); m = x.groupby(q, observed=True).net_r.mean()
            out.append({"group": grp, "feature": f, "n": len(x), "spearman": round(rho, 3), "p": round(p, 4), "meanR_lo": round(m["lo"], 3), "meanR_mid": round(m["mid"], 3), "meanR_hi": round(m["hi"], 3)})
    print(pd.DataFrame(out).to_string(index=False)); print("Bonferroni bar: p < 0.0042 (12 tests). Sign: features oriented so that HIGH = crowd positioned WITH the trade (contrarian predicts negative spearman).")
    x = D[["d_long_share_trade", "post_exit_24h_r"]].dropna(); rho, p = stats.spearmanr(x.d_long_share_trade, x.post_exit_24h_r)
    print(f"\nexit test: spearman(change in crowd positioning toward the trade during the trade, post-exit 24h R) = {rho:.3f} p={p:.3f} n={len(x)}; mean post-exit 24h R = {x.post_exit_24h_r.mean():+.3f}")
    D.to_csv(ROOT / "artifacts" / "oanda_books" / "p1p2_positioning_features.csv", index=False)
