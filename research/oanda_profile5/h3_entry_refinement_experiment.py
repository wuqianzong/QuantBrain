"""Entry refinement experiment (run after h3_exit_policy_panel). Entry-gate refinement: intra-bar M15 features, the exit statistic evaluated
at entry, seasonality, and alternative targets (sign, tail, clipped regression)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.metrics import roc_auc_score

from research.oanda_profile5.h3_context_gate_experiment import (PANEL, MODERN, PRE, FEATURE_SETS, XGB_PARAMS, EMBARGO, TOP_FRACTIONS, load, metrics,
                             one_position, summarize_pooled, evaluate_selection)  # noqa: E402

S = PANEL.parent

M15_FEATS = ["m15_first_cross_idx", "m15_frac_beyond", "m15_intrabar_pullback_atr", "m15_last4_vol_share", "m15_path_atr",
             "entry_rsi_mean", "entry_rsi_ub", "entry_rsi_rejected", "entry_rsi_last", "entry_rsi_slope", "entry_rsi_sd",
             "month", "dom"]


def load_v2(names):
    df = load(names)
    fr = [pd.read_csv(PANEL / f"entry_m15_{nm}.csv.gz", parse_dates=["signal_time"]) for nm in names]
    e = pd.concat(fr, ignore_index=True)
    df = df.merge(e, on=["panel_name", "signal_time"], how="left")
    df["y_tail"] = (df.pnl_cost_atr > 1.0).astype(int)
    df["y_reg"] = df.pnl_cost_atr.clip(-1.6, 5.0)
    return df


def walk_forward_v2(df, feats, target):
    preds = []
    folds = {}
    for year in range(2019, 2027):
        start = pd.Timestamp(f"{year}-01-01", tz="UTC")
        tr = df[df.release_time < start - EMBARGO]
        te = df[df.year == year].copy()
        if len(te) == 0:
            continue
        if target == "y_reg":
            m = xgb.XGBRegressor(**{k: v for k, v in XGB_PARAMS.items()}).fit(tr[feats], tr[target])
            te["score"], trs = m.predict(te[feats]), m.predict(tr[feats])
        else:
            m = xgb.XGBClassifier(**XGB_PARAMS).fit(tr[feats], tr[target])
            te["score"], trs = m.predict_proba(te[feats])[:, 1], m.predict_proba(tr[feats])[:, 1]
        te["thr50"], te["thr33"], te["thr20"] = [float(np.quantile(trs, 1 - f)) for f in TOP_FRACTIONS]
        folds[year] = float(roc_auc_score(te.y, te.score))
        preds.append(te)
    return pd.concat(preds, ignore_index=True), folds


def main():
    modern, pre = load_v2(MODERN), load_v2(PRE)
    sets = {
        "m15_only": M15_FEATS + ["side_buy"],
        "all_v2": FEATURE_SETS["all_with_cross"] + M15_FEATS,
    }
    report = {"walk_forward": {}, "reverse_time": {}}
    # univariate check of the entry-time exit statistic
    for nm, f in (("dev", modern[modern.year <= 2020]), ("recent", modern[modern.year >= 2021]), ("pre2015", pre)):
        g = f.dropna(subset=["entry_rsi_rejected"])
        a, b = g[g.entry_rsi_rejected == 1], g[g.entry_rsi_rejected == 0]
        print(f"entry RSI test {nm}: rejected {metrics(a)['pf']:.3f} (n {len(a)}) vs not rejected {metrics(b)['pf']:.3f} (n {len(b)})", flush=True)
        report.setdefault("entry_rsi_split", {})[nm] = {"rejected": metrics(a), "not_rejected": metrics(b)}
    for fs, feats in sets.items():
        for target in ("y", "y_tail", "y_reg"):
            pooled, folds = walk_forward_v2(modern, feats, target)
            summ = summarize_pooled(pooled)
            summ["per_fold_auc"] = folds
            report["walk_forward"][f"{fs}/{target}"] = summ
            print(f"A {fs}/{target}: AUC={summ['auc_pooled']:.3f} base PF={summ['baseline_all']['pf']:.3f} "
                  f"top50 PF={summ['top50']['all']['pf']:.3f} top33 PF={summ['top33']['all']['pf']:.3f} "
                  f"top20 PF={summ['top20']['all']['pf']:.3f} n20={summ['top20']['all']['trades']}", flush=True)
            # reverse time
            if target == "y_reg":
                m = xgb.XGBRegressor(**XGB_PARAMS).fit(modern[feats], modern[target])
                trs, tes = m.predict(modern[feats]), m.predict(pre[feats])
            else:
                m = xgb.XGBClassifier(**XGB_PARAMS).fit(modern[feats], modern[target])
                trs, tes = m.predict_proba(modern[feats])[:, 1], m.predict_proba(pre[feats])[:, 1]
            test = pre.copy()
            test["score"] = tes
            r = {"auc": float(roc_auc_score(test.y, test.score)), **evaluate_selection(test, trs)}
            report["reverse_time"][f"{fs}/{target}"] = r
            print(f"B {fs}/{target}: AUC={r['auc']:.3f} base PF={r['baseline_all']['pf']:.3f} top50 PF={r['top50']['all']['pf']:.3f} top33 PF={r['top33']['all']['pf']:.3f}", flush=True)
            if fs == "all_v2" and target == "y":
                report["feature_importance"] = dict(sorted(zip(feats, m.feature_importances_.tolist()), key=lambda kv: -kv[1]))
    (S / "reports" / "entry_refinement_experiment.json").write_text(json.dumps(report, indent=1, default=float))
    print("saved", flush=True)


if __name__ == "__main__":
    main()
