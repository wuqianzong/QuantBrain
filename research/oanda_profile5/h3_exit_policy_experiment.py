"""Exit-policy experiment (run after h3_exit_policy_panel). Audit the RSI exit statistic and test a learned rung-exit policy on the
stop-only rung records (identical records for every policy)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.metrics import roc_auc_score

from research.oanda_profile5.h3_context_gate_experiment import MODERN, PRE, metrics, PANEL  # noqa: E402

S = PANEL.parent
PATH_FEATS = ["rung", "progress", "bars", "mfe", "mae", "velocity", "bars_since_prev_rung", "pullback_from_mfe",
              "path_roughness", "frac_beyond_entry", "rsi_mean", "rsi_ub", "rsi_se", "rsi_last", "rsi_slope", "rsi_sd",
              "hour", "dow", "spread_now_atr", "side_buy"]
ENTRY_FEATS = ["breakout_atr", "body_atr", "range_atr", "atr_pct_480", "vol_ratio_40_480", "efficiency_40",
               "ret_160_atr", "bw_pct_120", "atr_over_price"]
XGB = dict(max_depth=3, n_estimators=300, learning_rate=0.03, min_child_weight=50, subsample=0.8,
           colsample_bytree=0.7, reg_lambda=5.0, n_jobs=8, random_state=7, tree_method="hist")
TAUS = np.round(np.arange(0.25, 0.71, 0.05), 2)
PURGE = pd.Timedelta(days=60)


def load_rungs(names):
    fr = []
    for nm in names:
        r = pd.read_csv(PANEL / f"rungs_{nm}.csv.gz", parse_dates=["signal_time"])
        p = pd.read_csv(PANEL / f"panel_{nm}.csv.gz", parse_dates=["signal_time"])
        r = r.merge(p[["signal_time"] + ENTRY_FEATS + ["pnl_gross_atr", "pnl_cost_atr", "exit_type", "entry_price"]], on="signal_time")
        fr.append(r)
    df = pd.concat(fr, ignore_index=True)
    df["side_buy"] = (df.side == "BUY").astype(int)
    df["trade_id"] = df.panel_name + "|" + df.signal_time.astype(str)
    return df


def load_trades(names):
    fr = [pd.read_csv(PANEL / f"panel_{nm}.csv.gz", parse_dates=["signal_time"]).assign(panel_name=nm) for nm in names]
    t = pd.concat(fr, ignore_index=True)
    t["trade_id"] = t.panel_name + "|" + t.signal_time.astype(str)
    return t[t.exit_type != "CENSORED"]


def replay(rungs: pd.DataFrame, trades: pd.DataFrame, exit_flag: pd.Series, label: str) -> pd.DataFrame:
    """P&L per trade: progress at first rung where exit_flag is True; otherwise -1.5 (stop).
    Trades that never reached a rung are stops. Costs: use panel slippage+financing proxy (gross->cost delta)."""
    r = rungs.assign(flag=exit_flag.to_numpy()).sort_values(["trade_id", "rung"])
    first = r[r.flag].groupby("trade_id").progress.first()
    pnl = pd.Series(-1.5, index=trades.trade_id.to_numpy())
    pnl.loc[first.index.intersection(pnl.index)] = first.loc[first.index.intersection(pnl.index)]
    out = trades[["trade_id", "instrument", "era", "year", "pnl_gross_atr", "pnl_cost_atr"]].copy()
    out[f"pnl_{label}"] = pnl.loc[out.trade_id].to_numpy()
    # cost proxy: same slippage; financing scaled by holding is unknown here -> apply the frozen trade's cost delta
    out[f"pnl_{label}_cost"] = out[f"pnl_{label}"] + (out.pnl_cost_atr - out.pnl_gross_atr)
    return out


def summarize(out, col):
    res = {}
    for nm, f in (("modern", out[out.era == "modern"]), ("dev", out[(out.era == "modern") & (out.year <= 2020)]),
                  ("recent", out[(out.era == "modern") & (out.year >= 2021)]), ("pre2015", out[out.era == "pre2015"])):
        res[nm] = metrics(f, col)
    res["by_instrument"] = {k: metrics(g, col) for k, g in out.groupby("instrument")}
    return res


def fmt(m):
    return f"PF {m['pf']:.3f} mean {m['mean']:+.3f} n {m['trades']}"


def main():
    rungs = load_rungs(MODERN + PRE)
    trades = load_trades(MODERN + PRE)
    rungs = rungs[rungs.trade_id.isin(trades.trade_id)]
    report = {}

    # ---------- 1. audit of the exit statistic
    first_rung = rungs[rungs.rung == 1].dropna(subset=["rsi_mean"])
    naive_se = first_rung.rsi_sd / np.sqrt(30)
    rej = first_rung[first_rung.rsi_rejected == 1]
    acc = first_rung[first_rung.rsi_rejected == 0]
    audit = {
        "records_first_rung": int(len(first_rung)),
        "hac3_se_median": float(first_rung.rsi_se.median()),
        "naive_iid_se_median": float(naive_se.median()),
        "implied_cutoff_on_mean": {"max_rejected_mean": float(rej.rsi_mean.max()), "min_accepted_mean": float(acc.rsi_mean.min()),
                                   "p95_rejected_mean": float(rej.rsi_mean.quantile(0.95)), "p05_accepted_mean": float(acc.rsi_mean.quantile(0.05))},
        "rejection_rate_by_rung": {int(k): float(g.rsi_rejected.mean()) for k, g in rungs.dropna(subset=["rsi_rejected"]).groupby("rung") if k <= 8},
        "auc_next_rung": {},
    }
    for f in ("rsi_mean", "rsi_ub", "rsi_last", "rsi_slope", "velocity", "pullback_from_mfe", "bars", "path_roughness"):
        d = rungs.dropna(subset=[f])
        audit["auc_next_rung"][f] = float(roc_auc_score(d.next_rung_reached, d[f]))
    report["audit"] = audit
    print("AUDIT", json.dumps(audit, indent=1), flush=True)

    # parity: frozen RSI rule replay must equal panel pnl_gross
    rsi_out = replay(rungs, trades, rungs.rsi_rejected == 1, "rsi")
    diff = (rsi_out.pnl_rsi - rsi_out.pnl_gross_atr).abs()
    print("PARITY frozen rule replay: max abs diff", float(diff.max()), "mismatches", int((diff > 1e-9).sum()), flush=True)

    # ---------- 2. threshold-on-mean rules (the test is effectively a threshold)
    thr_res = {}
    for T in range(50, 66):
        o = replay(rungs, trades, rungs.rsi_mean < T, f"t{T}")
        thr_res[T] = summarize(o, f"pnl_t{T}_cost")
        print(f"mean<{T}: dev {fmt(thr_res[T]['dev'])} | recent {fmt(thr_res[T]['recent'])} | pre {fmt(thr_res[T]['pre2015'])}", flush=True)
    report["threshold_rules"] = {str(k): {p: v[p] for p in ("dev", "recent", "pre2015", "modern")} for k, v in thr_res.items()}
    base = summarize(rsi_out, "pnl_rsi_cost")
    report["frozen_rsi_rule"] = base
    print("FROZEN:", "dev", fmt(base["dev"]), "| recent", fmt(base["recent"]), "| pre", fmt(base["pre2015"]), flush=True)
    # oracle on identical records
    orc = replay(rungs, trades, rungs.rung == rungs.max_rung_final, "oracle")
    report["oracle"] = summarize(orc, "pnl_oracle_cost")
    print("ORACLE:", fmt(report["oracle"]["modern"]), fmt(report["oracle"]["pre2015"]), flush=True)

    # ---------- 3. learned rung policy, purged walk-forward
    feats = PATH_FEATS + ENTRY_FEATS
    modern = rungs[rungs.era == "modern"]
    pre = rungs[rungs.era == "pre2015"]
    scored = []
    fold_info = {}
    QS = np.round(np.arange(0.05, 0.96, 0.05), 2)
    for year in range(2019, 2027):
        start = pd.Timestamp(f"{year}-01-01", tz="UTC")
        val_start = pd.Timestamp(f"{year - 1}-01-01", tz="UTC")
        te = modern[modern.year == year].copy()
        if len(te) == 0:
            continue
        # step 1: fit on < year-1, pick the exit quantile on the validation year (year-1)
        tr1 = modern[modern.signal_time < val_start - PURGE]
        va = modern[modern.year == year - 1].copy()
        m1 = xgb.XGBClassifier(**XGB).fit(tr1[feats], tr1.next_rung_reached)
        va["p"] = m1.predict_proba(va[feats])[:, 1]
        tr1_scores = m1.predict_proba(tr1[feats])[:, 1]
        va_trades = trades[(trades.era == "modern") & (trades.year == year - 1)]
        best = None
        for q in QS:
            tau = float(np.quantile(tr1_scores, q))
            v = replay(va, va_trades, va.p < tau, "m").pnl_m_cost.mean()
            if best is None or v > best[1]:
                best = (q, v, tau)
        # step 2: refit on everything before the test year, map the chosen quantile through the refit scores
        tr = modern[modern.signal_time < start - PURGE]
        m = xgb.XGBClassifier(**XGB).fit(tr[feats], tr.next_rung_reached)
        te["p"] = m.predict_proba(te[feats])[:, 1]
        te["tau"] = float(np.quantile(m.predict_proba(tr[feats])[:, 1], best[0]))
        fold_info[year] = {"train_records": int(len(tr)), "test_records": int(len(te)), "exit_quantile": float(best[0]),
                           "tau": float(te.tau.iloc[0]), "validation_mean_atr": float(best[1]),
                           "auc_next_rung": float(roc_auc_score(te.next_rung_reached, te.p))}
        scored.append(te)
        print(f"fold {year}: q={best[0]} tau={te.tau.iloc[0]:.3f} val_mean={best[1]:+.3f} AUC={fold_info[year]['auc_next_rung']:.3f}", flush=True)
    sc = pd.concat(scored)
    sc_trades = trades[(trades.era == "modern") & (trades.year >= 2019)]
    res = {"folds": fold_info, "auc_pooled": float(roc_auc_score(sc.next_rung_reached, sc.p))}
    for label, flag in (("model", sc.p < sc.tau), ("model_or_rsi", (sc.p < sc.tau) | (sc.rsi_rejected == 1)),
                        ("rsi", sc.rsi_rejected == 1)):
        o = replay(sc, sc_trades, flag, label)
        res[label] = summarize(o, f"pnl_{label}_cost")
        res[label]["by_year"] = {int(k): metrics(g, f"pnl_{label}_cost") for k, g in o.groupby("year")}
        print(f"WF 2019-2026 {label}: {fmt(res[label]['modern'])} | by instrument "
              + ", ".join(f"{k} {v['pf']:.2f}" for k, v in res[label]["by_instrument"].items()), flush=True)
    # reverse time
    dev = modern[modern.signal_time < pd.Timestamp("2021-01-01", tz="UTC") - PURGE]
    m1 = xgb.XGBClassifier(**XGB).fit(dev[feats], dev.next_rung_reached)
    va = modern[modern.year >= 2021].assign(p=lambda f: m1.predict_proba(f[feats])[:, 1])
    va_trades = trades[(trades.era == "modern") & (trades.year >= 2021)]
    dev_scores = m1.predict_proba(dev[feats])[:, 1]
    best = max(((q, replay(va, va_trades, va.p < float(np.quantile(dev_scores, q)), "m").pnl_m_cost.mean()) for q in QS), key=lambda x: x[1])
    m = xgb.XGBClassifier(**XGB).fit(modern[feats], modern.next_rung_reached)
    tau = float(np.quantile(m.predict_proba(modern[feats])[:, 1], best[0]))
    pre_p = pre.assign(p=m.predict_proba(pre[feats])[:, 1])
    pt = trades[trades.era == "pre2015"]
    rev = {"exit_quantile": float(best[0]), "tau": tau, "validation_mean_atr": float(best[1]),
           "auc_next_rung": float(roc_auc_score(pre_p.next_rung_reached, pre_p.p))}
    for label, flag in (("model", pre_p.p < tau), ("model_or_rsi", (pre_p.p < tau) | (pre_p.rsi_rejected == 1)), ("rsi", pre_p.rsi_rejected == 1)):
        o = replay(pre_p, pt, flag, label)
        rev[label] = summarize(o, f"pnl_{label}_cost")["pre2015"]
        print(f"REVERSE 2005-2014 {label}: {fmt(rev[label])}", flush=True)
    imp = dict(sorted(zip(feats, m.feature_importances_.tolist()), key=lambda kv: -kv[1]))
    rev["feature_importance"] = imp
    res["reverse_time"] = rev
    report["learned_policy"] = res
    (S / "reports" / "exit_policy_experiment.json").write_text(json.dumps(report, indent=1, default=float))
    print("saved", flush=True)


if __name__ == "__main__":
    main()
