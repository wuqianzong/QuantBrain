"""Run after trend_feasibility: the 49-instrument non-FX equal-class trend
portfolio under conservative financing regimes (base rate + OANDA markup, no
roll-yield assumption). Output: artifacts/oanda_universe_d1/reports/trend_financing_regimes.json"""
from __future__ import annotations

import json

import pandas as pd

from research.oanda_universe import trend_feasibility as U

REGIMES = {
    "today_base5_markup1.2": (-0.062, 0.012),
    "2010s_base0.5": (-0.017, -0.007),
    "markup_only": (-0.012, -0.012),
    "gross_no_financing": (0.0, 0.0),
}
LOOKBACK_SETS = [(60,), (120,), (250,), (20, 60, 120), (60, 120, 250), (120, 250, 500)]


def main() -> None:
    names = sorted(p.name.replace("_d1_bid.csv.gz", "") for p in U.RAW.glob("*_d1_bid.csv.gz"))
    data = {n: d for n in names if (d := U.load(n)) is not None}
    nonfx = [n for n in data if U.asset_class(n) in ("metals", "energy", "ags", "indices")]
    cls = {c: [n for n in nonfx if U.asset_class(n) == c] for c in ("metals", "energy", "ags", "indices")}
    report = {"universe": nonfx, "regimes": {}, "lookback_robustness_markup_only": {}}

    def portfolio(lr, sr, lookbacks):
        U.costs = lambda name: (lr, sr)
        U.LOOKBACKS = lookbacks
        sims = {n: U.simulate(n, data[n], "A") for n in nonfx}
        frames = {k: pd.DataFrame({n: getattr(s, k) for n, s in sims.items()}) for k in ("net", "gross", "fin", "spread")}
        return {k: pd.DataFrame({c: f[cols].mean(axis=1) for c, cols in cls.items()}).mean(axis=1) for k, f in frames.items()}

    def summarize(p):
        vol = U.stats(p["net"])["ann_vol"]
        k = 0.10 / vol
        out = {"scale_to_10pct_vol": k, "financing_drag_pa_at_10pct": float(-(p["fin"].mean() * 252 * k)),
               "spread_slippage_drag_pa_at_10pct": float(-(p["spread"].mean() * 252 * k)), "periods": {},
               "yearly_net_at_10pct": {int(y): float(v * k) for y, v in p["net"].groupby(p["net"].index.year).sum().items()}}
        for pname, (s, e) in U.PERIODS.items():
            st, sg = U.stats(p["net"].loc[s:e]), U.stats(p["gross"].loc[s:e])
            out["periods"][pname] = {"net_sharpe": st["sharpe"], "gross_sharpe": sg["sharpe"],
                                     "net_return_at_10pct": st["ann_return"] * k, "max_dd_at_10pct": st["max_dd"] * k}
        return out

    for name, (lr, sr) in REGIMES.items():
        report["regimes"][name] = summarize(portfolio(lr, sr, (60, 120, 250)))
        print(name, {p: round(v["net_sharpe"], 2) for p, v in report["regimes"][name]["periods"].items()}, flush=True)
    for lb in LOOKBACK_SETS:
        report["lookback_robustness_markup_only"][str(lb)] = summarize(portfolio(-0.012, -0.012, lb))
        print(lb, {p: round(v["net_sharpe"], 2) for p, v in report["lookback_robustness_markup_only"][str(lb)]["periods"].items()}, flush=True)
    path = U.OUT / "trend_financing_regimes.json"
    path.write_text(json.dumps(report, indent=1, default=float))
    print("saved", path)


if __name__ == "__main__":
    main()
