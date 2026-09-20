"""Run: python -m research.oanda_universe.trend_feasibility (after download_d1). Feasibility test for the proposed successor: slow, vol-scaled trend following
across the whole OANDA universe (D1), with embedded spread, spread-relative
slippage and current OANDA financing by side as a forward cost stress.

Variant A  TSMOM ensemble (60/120/250-day sign votes), weekly rebalance,
           vol-scaled continuous position.
Variant B  Donchian 100-day close breakout, 3xATR(20) trailing stop, vol-sized
           discrete position (the H3 breakout family lifted to daily).
No parameter search: one predeclared setting per variant.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "artifacts" / "oanda_universe_d1" / "raw"
META = json.loads((ROOT / "artifacts" / "oanda_universe_d1" / "instruments.json").read_text())
OUT = ROOT / "artifacts" / "oanda_universe_d1" / "reports"
OUT.mkdir(parents=True, exist_ok=True)

TARGET_VOL = 0.10          # per-instrument annualized vol target
VOL_SPAN = 40
LOOKBACKS = (60, 120, 250)
DONCHIAN = 100
ATR_N, ATR_MULT = 20, 3.0
SLIPPAGE_FRAC_OF_SPREAD = 0.10
CRYPTO = {"BTC_USD", "ETH_USD", "LTC_USD", "BCH_USD"}
PERIODS = {"2005-2014": ("2005-01-01", "2014-12-31"), "2015-2020": ("2015-01-01", "2020-12-31"),
           "2021-2026": ("2021-01-01", "2026-12-31"), "all": ("2005-01-01", "2026-12-31")}


def asset_class(name: str) -> str:
    if name in CRYPTO:
        return "crypto"
    if name.startswith(("XAU", "XAG", "XPT", "XPD", "XCU")):
        return "metals"
    if name.startswith(("BCO", "WTICO", "NATGAS")):
        return "energy"
    if name.startswith(("CORN", "WHEAT", "SOYBN", "SUGAR")):
        return "ags"
    if name.startswith(("USB", "DE10YB", "UK10YB")):
        return "bonds"
    if re.fullmatch(r"[A-Z]{3}_[A-Z]{3}", name):
        return "fx"
    return "indices"


def load(name: str) -> pd.DataFrame | None:
    b = pd.read_csv(RAW / f"{name}_d1_bid.csv.gz", parse_dates=["time"])
    a = pd.read_csv(RAW / f"{name}_d1_ask.csv.gz", parse_dates=["time"])
    if len(b) < 800:
        return None
    df = pd.DataFrame({"date": b.time.dt.tz_localize(None).dt.normalize(), "bo": b.open, "bh": b.high, "bl": b.low, "bc": b.close,
                       "ao": a.open, "ah": a.high, "al": a.low, "ac": a.close})
    df = df.drop_duplicates("date").set_index("date").sort_index()
    df["mid"] = (df.bc + df.ac) / 2
    df["mid_open"] = (df.bo + df.ao) / 2
    df["half_spread_open"] = (df.ao - df.bo) / 2 / df.mid_open
    df = df[(df.mid > 0) & (df.half_spread_open >= 0) & (df.half_spread_open < 0.05)]
    return df


def costs(name):
    m = META[name]
    lr, sr = m.get("longRate"), m.get("shortRate")
    return (float(lr) if lr is not None else 0.0), (float(sr) if sr is not None else 0.0)


def simulate(name: str, df: pd.DataFrame, variant: str) -> pd.DataFrame:
    px = df.mid
    ret = px.pct_change()
    vol = ret.ewm(span=VOL_SPAN, min_periods=VOL_SPAN).std() * np.sqrt(252)
    if variant == "A":
        votes = sum(np.sign(px / px.shift(L) - 1.0) for L in LOOKBACKS) / len(LOOKBACKS)
        target = votes * (TARGET_VOL / vol)
        # weekly rebalance: hold the Friday-close target through the week
        is_friday = df.index.dayofweek == 4
        target = target.where(is_friday).ffill()
    else:
        hi = px.rolling(DONCHIAN).max().shift(1)
        lo = px.rolling(DONCHIAN).min().shift(1)
        tr = pd.concat([df.mid.rolling(1).max() * 0 + (df.ah - df.bl), (df.ah - px.shift(1)).abs(), (df.bl - px.shift(1)).abs()], axis=1).max(axis=1)
        atr = tr.rolling(ATR_N).mean()
        pos = np.zeros(len(px))
        side, best = 0, np.nan
        pxv, hiv, lov, atrv, volv = px.to_numpy(), hi.to_numpy(), lo.to_numpy(), atr.to_numpy(), vol.to_numpy()
        size = 0.0
        for i in range(len(px)):
            if np.isnan(hiv[i]) or np.isnan(atrv[i]) or np.isnan(volv[i]):
                continue
            if side == 0:
                if pxv[i] > hiv[i]:
                    side, best, size = 1, pxv[i], TARGET_VOL / volv[i]
                elif pxv[i] < lov[i]:
                    side, best, size = -1, pxv[i], TARGET_VOL / volv[i]
            else:
                best = max(best, pxv[i]) if side == 1 else min(best, pxv[i])
                if (side == 1 and pxv[i] < best - ATR_MULT * atrv[i]) or (side == -1 and pxv[i] > best + ATR_MULT * atrv[i]):
                    side = 0
                elif side == 1 and pxv[i] < lov[i]:
                    side, best, size = -1, pxv[i], TARGET_VOL / volv[i]
                elif side == -1 and pxv[i] > hiv[i]:
                    side, best, size = 1, pxv[i], TARGET_VOL / volv[i]
            pos[i] = side * size
        target = pd.Series(pos, index=px.index)
    target = target.clip(-4.0, 4.0).fillna(0.0)
    # position decided at close t, held from open t+1; P&L on close-to-close of the next day, entry at open cost
    held = target.shift(1).fillna(0.0)
    gross = held * ret
    turnover = (target - target.shift(1)).abs().shift(1).fillna(0.0)  # executed at next open
    spread_cost = turnover * df.half_spread_open * (1.0 + SLIPPAGE_FRAC_OF_SPREAD)
    lr, sr = costs(name)
    days = pd.Series(df.index, index=df.index).diff().dt.days.fillna(1).clip(lower=1)
    # OANDA: rate is annual; positive = credit. long position charged lr, short charged sr.
    fin = np.where(held > 0, held * lr, np.where(held < 0, -held * sr, 0.0)) * days / 365.0
    net = gross - spread_cost + fin
    out = pd.DataFrame({"gross": gross, "spread": -spread_cost, "fin": fin, "net": net, "pos": held}, index=df.index)
    return out.dropna()


def stats(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 100:
        return {"days": int(len(r))}
    ann = r.mean() * 252
    vol = r.std() * np.sqrt(252)
    eq = (1 + r).cumprod()
    dd = (eq / eq.cummax() - 1).min()
    return {"days": int(len(r)), "ann_return": float(ann), "ann_vol": float(vol), "sharpe": float(ann / vol) if vol else 0.0,
            "max_dd": float(dd)}


def main():
    names = sorted(p.name.replace("_d1_bid.csv.gz", "") for p in RAW.glob("*_d1_bid.csv.gz"))
    report = {"universe": len(names), "variants": {}}
    per_inst = {}
    for variant in ("A", "B"):
        rets = {}
        rows = {}
        for nm in names:
            df = load(nm)
            if df is None:
                continue
            sim = simulate(nm, df, variant)
            rets[nm] = sim
            rows[nm] = {"class": asset_class(nm), **{k: stats(sim[k]) for k in ("gross", "net")},
                        "cost_drag_pa": float(-(sim.spread.mean()) * 252), "fin_drag_pa": float(-(sim.fin.mean()) * 252),
                        "long_rate": costs(nm)[0], "short_rate": costs(nm)[1]}
        per_inst[variant] = rows
        # portfolio: equal-weight average of instrument net returns (each already vol-targeted), by class and total
        net = pd.DataFrame({k: v.net for k, v in rets.items()})
        gross = pd.DataFrame({k: v.gross for k, v in rets.items()})
        classes = {c: [n for n in net.columns if asset_class(n) == c] for c in ("fx", "metals", "energy", "ags", "indices", "bonds", "crypto")}
        res = {}
        for cname, cols in classes.items():
            if not cols:
                continue
            pnet, pgross = net[cols].mean(axis=1), gross[cols].mean(axis=1)
            res[cname] = {"n": len(cols)}
            for pname, (s, e) in PERIODS.items():
                sl = slice(pd.Timestamp(s), pd.Timestamp(e))
                res[cname][pname] = {"net": stats(pnet.loc[sl]), "gross": stats(pgross.loc[sl])}
        ex_crypto = [n for n in net.columns if asset_class(n) != "crypto"]
        # inverse-vol equal-risk across classes: average of class portfolios (excluding crypto)
        class_ports = pd.DataFrame({c: net[cols].mean(axis=1) for c, cols in classes.items() if cols and c != "crypto"})
        class_gross = pd.DataFrame({c: gross[cols].mean(axis=1) for c, cols in classes.items() if cols and c != "crypto"})
        res["portfolio_equal_instrument_ex_crypto"] = {}
        res["portfolio_equal_class_ex_crypto"] = {}
        for pname, (s, e) in PERIODS.items():
            sl = slice(pd.Timestamp(s), pd.Timestamp(e))
            res["portfolio_equal_instrument_ex_crypto"][pname] = {"net": stats(net[ex_crypto].mean(axis=1).loc[sl]), "gross": stats(gross[ex_crypto].mean(axis=1).loc[sl])}
            res["portfolio_equal_class_ex_crypto"][pname] = {"net": stats(class_ports.mean(axis=1).loc[sl]), "gross": stats(class_gross.mean(axis=1).loc[sl])}
        # yearly net Sharpe of the equal-class portfolio
        yr = class_ports.mean(axis=1)
        res["portfolio_equal_class_yearly_net_return"] = {int(y): float(g.sum()) for y, g in yr.groupby(yr.index.year)}
        share_pos = {c: float(np.mean([rows[n]["net"].get("sharpe", 0) > 0 for n in cols])) for c, cols in classes.items() if cols}
        res["share_of_instruments_net_positive_by_class"] = share_pos
        # cost screen from metadata only: expected financing drag at target vol = TARGET_VOL/vol * mean(|long|,|short| charges)
        screened = []
        for n in ex_crypto:
            lr, sr = costs(n)
            v = rets[n].pos.abs().mean()  # average absolute position (notional / equity) actually held
            exp_drag = v * (max(-lr, 0) + max(-sr, 0)) / 2.0
            rows[n]["expected_fin_drag_pa"] = float(exp_drag)
            if exp_drag < 0.015:
                screened.append(n)
        res["cost_screen"] = {"rule": "avg |position| x mean side charge < 1.5% p.a.", "kept": len(screened),
                              "kept_by_class": {c: len([n for n in screened if asset_class(n) == c]) for c in classes}}
        sc_cls = {c: [n for n in screened if asset_class(n) == c] for c in classes}
        sc_ports = pd.DataFrame({c: net[cols].mean(axis=1) for c, cols in sc_cls.items() if cols})
        sc_gross = pd.DataFrame({c: gross[cols].mean(axis=1) for c, cols in sc_cls.items() if cols})
        res["portfolio_cost_screened_equal_class"] = {}
        for pname, (s, e) in PERIODS.items():
            sl = slice(pd.Timestamp(s), pd.Timestamp(e))
            res["portfolio_cost_screened_equal_class"][pname] = {"net": stats(sc_ports.mean(axis=1).loc[sl]), "gross": stats(sc_gross.mean(axis=1).loc[sl])}
        ys = sc_ports.mean(axis=1)
        res["portfolio_cost_screened_yearly_net_return"] = {int(y): float(g.sum()) for y, g in ys.groupby(ys.index.year)}
        sc_ports.mean(axis=1).to_csv(OUT / f"universe_portfolio_{variant}_screened_net_daily.csv")
        print("cost screen kept:", res["cost_screen"], flush=True)
        for pname in PERIODS:
            st, sg = res["portfolio_cost_screened_equal_class"][pname]["net"], res["portfolio_cost_screened_equal_class"][pname]["gross"]
            print(f"  screened equal-class {pname}: net SR {st.get('sharpe', float('nan')):+.2f} (gross {sg.get('sharpe', float('nan')):+.2f}) ret {st.get('ann_return', float('nan')):+.1%} vol {st.get('ann_vol', float('nan')):.1%} dd {st.get('max_dd', float('nan')):+.0%}", flush=True)
        print("  screened yearly:", {k: f"{v:+.1%}" for k, v in res["portfolio_cost_screened_yearly_net_return"].items()}, flush=True)
        worst = sorted(((rows[n]["fin_drag_pa"], n) for n in rows), reverse=True)[:8]
        print("  worst financing drag:", [(n, round(d, 3)) for d, n in worst], flush=True)
        report["variants"][variant] = res
        net[ex_crypto].mean(axis=1).to_csv(OUT / f"universe_portfolio_{variant}_net_daily.csv")
        print(f"\n===== Variant {variant} =====", flush=True)
        for cname in list(classes) + ["portfolio_equal_instrument_ex_crypto", "portfolio_equal_class_ex_crypto"]:
            if cname not in res:
                continue
            line = f"{cname:38s}"
            for pname in PERIODS:
                st = res[cname][pname]["net"]
                sg = res[cname][pname]["gross"]
                line += f" | {pname}: net SR {st.get('sharpe', float('nan')):+.2f} ({sg.get('sharpe', float('nan')):+.2f} gross) ret {st.get('ann_return', float('nan')):+.1%} dd {st.get('max_dd', float('nan')):+.0%}"
            print(line, flush=True)
        print("yearly net return, equal-class portfolio:", {k: f"{v:+.1%}" for k, v in res["portfolio_equal_class_yearly_net_return"].items()}, flush=True)
        print("share net-positive instruments by class:", {k: f"{v:.0%}" for k, v in share_pos.items()}, flush=True)
        drag = pd.DataFrame(rows).T
        print("median cost drag p.a. by class:", drag.cost_drag_pa.astype(float).groupby(drag["class"]).median().round(4).to_dict(), flush=True)
        print("median financing drag p.a. by class:", drag.fin_drag_pa.astype(float).groupby(drag["class"]).median().round(4).to_dict(), flush=True)
    report["per_instrument"] = per_inst
    (OUT / "trend_feasibility.json").write_text(json.dumps(report, indent=1, default=float))
    print("saved", flush=True)


if __name__ == "__main__":
    main()
