"""Pre-declared unconditional test: does OANDA client positioning predict EUR/USD returns?
Hourly snapshots (position book and, when present, order book). Features at snapshot time k, used for
returns from the next H1 open after k + 2 minutes (live-safe):
  z_long_share   long_share minus its trailing 30-day mean, divided by trailing 30-day sd (contrarian: negative)
  long_share     raw level
  underwater     (long_above - short_below) / total
  stop_pressure  order book (long_near_above - short_near_below) / total
Horizons: 1h, 4h, 24h, 120h. Spearman per horizon, DESIGN 2017-06..2020-12, VALID 2021..2026, Bonferroni over
4 features x 4 horizons = 16 (p < 0.0031). Then one pre-declared strategy: position = -z_long_share clipped to
[-1,1], rebalanced every 4 hours, costs = half spread on changes, on H1 mid-open returns.
"""
from __future__ import annotations
import numpy as np, pandas as pd
from scipy import stats
from research.fx_lab.data import bars
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; B = ROOT / "artifacts" / "oanda_books"

def load(book):
    s = pd.read_csv(B / f"EUR_USD_{book}_h60_summary.csv.gz"); s["time"] = pd.to_datetime(s.time, utc=True)
    return s.drop_duplicates("time").set_index("time").sort_index()

pb = load("positionBook")
try: ob = load("orderBook")
except FileNotFoundError: ob = None
h1 = bars("EUR_USD", "H1")
print("position book hourly rows:", len(pb), pb.index.min(), pb.index.max(), "| order book rows:", 0 if ob is None else len(ob))
F = pd.DataFrame(index=pb.index)
F["long_share"] = pb.long_share
roll = pb.long_share.rolling(24 * 30, min_periods=24 * 10)
F["z_long_share"] = (pb.long_share - roll.mean()) / roll.std()
F["underwater"] = (pb.long_above - pb.short_below) / (pb.long_total + pb.short_total)
if ob is not None:
    o = ob.reindex(pb.index); F["stop_pressure"] = (o.long_near_above - o.short_near_below) / (o.long_total + o.short_total)
# forward returns from the next H1 open after k
op = h1.mid_o
pos = op.index.searchsorted(F.index + pd.Timedelta(minutes=2), side="left")
ok = pos < len(op) - 130
F = F[ok]; pos = pos[ok]
for hz in (1, 4, 24, 120):
    F[f"fwd_{hz}h"] = (op.values[pos + hz] - op.values[pos]) / 1e-4
rows = []
for wn, (a, b) in (("DESIGN", ("2017-06-01", "2021-01-01")), ("VALID", ("2021-01-01", "2026-09-05"))):
    d = F.loc[a:b]
    for f in [c for c in ("z_long_share", "long_share", "underwater", "stop_pressure") if c in d]:
        for hz in (1, 4, 24, 120):
            x = d[[f, f"fwd_{hz}h"]].dropna()
            if len(x) < 200: continue
            rho_all, _ = stats.spearmanr(x[f], x[f"fwd_{hz}h"])
            # non-overlapping subsamples: one observation every hz hours, median p over offsets
            ps, rs = [], []
            for off in range(0, hz, max(1, hz // 6)):
                y = x.iloc[off::hz]
                if len(y) < 30: continue
                r_, p_ = stats.spearmanr(y[f], y[f"fwd_{hz}h"]); ps.append(p_); rs.append(r_)
            rows.append({"window": wn, "feature": f, "horizon": f"{hz}h", "n_all": len(x), "spearman": round(rho_all, 4), "n_nonoverlap": len(x) // hz, "p_nonoverlap_median": round(float(np.median(ps)), 4) if ps else None})
R = pd.DataFrame(rows); print(R.to_string(index=False)); print("Bonferroni bar p < 0.0031")
# REGISTERED 2026-09-17 after the design-window preview: contrarian on the raw long-share level, daily.
# signal = -(long_share - m) / sd, m and sd from the DESIGN window only, clipped to [-1, 1], sampled at 21:00 UTC,
# applied from the next H1 bar, held until the next daily sample. Judged on VALID only.
m_d, sd_d = F.loc["2017-06-01":"2021-01-01"].long_share.mean(), F.loc["2017-06-01":"2021-01-01"].long_share.std()
sig_raw = (-(F.long_share - m_d) / sd_d).clip(-1, 1)
sig_raw = sig_raw[sig_raw.index.hour == 21]
w2 = sig_raw.reindex(h1.index, method="ffill").shift(1).fillna(0)
g2 = w2 * (op.shift(-1) - op); c2 = w2.diff().abs().fillna(0) * ((h1.ao - h1.bo) / 2 + 0.1e-4); n2 = (g2 - c2).dropna() / 1e-4
for wn, (a, b) in (("DESIGN (in-sample for this rule)", ("2017-06-01", "2021-01-01")), ("VALID", ("2021-01-01", "2026-09-05"))):
    x = n2.loc[a:b]; daily = x.groupby(x.index.floor("1D")).sum(); daily = daily[daily.index.dayofweek < 5]
    sh = daily.mean() / daily.std() * np.sqrt(252) if daily.std() > 0 else 0
    yrs = daily.groupby(daily.index.year).sum().round(0).to_dict()
    print(f"raw-level contrarian daily {wn}: net pips/yr {daily.mean()*252:+.0f} sharpe {sh:+.2f} t {daily.mean()/daily.std()*np.sqrt(len(daily)):+.2f} avg|w| {w2.loc[a:b].abs().mean():.2f} yearly {yrs}")
print("long_share design mean %.3f sd %.3f" % (m_d, sd_d))
# pre-declared strategy: contrarian z-score, rebalance every 4h
sig = (-F.z_long_share.clip(-2, 2) / 2).fillna(0)
sig = sig[sig.index.hour % 4 == 0]
w = sig.reindex(h1.index, method="ffill").shift(1).fillna(0)   # applied from the next H1 bar
ret = op.shift(-1) - op
gross = w * ret; cost = w.diff().abs().fillna(0) * ((h1.ao - h1.bo) / 2 + 0.1e-4)
net = (gross - cost).dropna() / 1e-4   # pips per unit position
for wn, (a, b) in (("DESIGN", ("2017-06-01", "2021-01-01")), ("VALID", ("2021-01-01", "2026-09-05"))):
    x = net.loc[a:b]; daily = x.groupby(x.index.floor("1D")).sum(); daily = daily[daily.index.dayofweek < 5]
    sh = daily.mean() / daily.std() * np.sqrt(252) if daily.std() > 0 else 0
    print(f"contrarian z strategy {wn}: net pips/yr {daily.mean()*252:+.0f}  sharpe {sh:+.2f}  gross pips/yr {(gross.loc[a:b]/1e-4).sum()/max(1,len(daily))*252:+.0f}  cost pips/yr {(cost.loc[a:b]/1e-4).sum()/max(1,len(daily))*252:+.0f}  avg |w| {w.loc[a:b].abs().mean():.2f}")
