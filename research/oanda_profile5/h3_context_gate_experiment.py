"""Context-gate experiment (run after h3_context_gate_panel): pooled, purged walk-forward XGBoost meta-label gate on the frozen H3 runner.

Evaluations
  Reports go to artifacts/oanda_profile5_h3_context_gate/reports.
  A. pooled 7-major expanding walk-forward, test years 2019-2026, 7-day embargo,
     training restricted to trades released before the fold starts.
  B. reverse-time: train on 2015-2026 (all 7 majors), test on untouched 2005-2014
     EUR/USD + USD/JPY.
  C. label-permutation null for A.
  D. what a gate of a given AUC is worth (synthetic score mixing).
"""
from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.impute import SimpleImputer

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[2]
from research.oanda_profile5.h3_portfolio_cost_validation import select_with_concurrency_cap  # noqa: E402

S = ROOT / "artifacts" / "oanda_profile5_h3_context_gate" / "reports"
S.mkdir(parents=True, exist_ok=True)
PANEL = S.parent / "panel"
MODERN = ["EUR_USD", "USD_JPY", "GBP_USD", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF"]
PRE = ["EUR_USD_PRE", "USD_JPY_PRE"]
USD_BASE = {"USD_JPY", "USD_CAD", "USD_CHF"}

LOCAL14 = ["breakout_atr", "body_atr", "range_atr", "directional_close_location", "entry_gap_atr",
           "band_width_atr", "band_expansion_atr", "directional_bb_mid_slope_3_atr", "atr_percentile_100",
           "atr_ratio_3", "directional_return_3_atr", "directional_return_8_atr", "efficiency_10", "volume_ratio_20"]
CONTEXT = ["ret_40_atr", "ret_160_atr", "ret_480_atr", "sma_dist_160_atr", "sma_dist_480_atr", "bw_pct_120",
           "bw_pct_480", "atr_pct_480", "vol_ratio_40_480", "efficiency_40", "efficiency_160", "range_pos_480",
           "bars_since_outside", "same_side_breakouts_80", "opposite_breakouts_80", "hour_utc", "dow",
           "spread_atr", "atr_over_price", "prev_resolved_pnl", "prev3_resolved_mean"]
CROSS = ["usd_factor_40", "usd_factor_160"]
FEATURE_SETS = {
    "local14": LOCAL14 + ["side_buy"],
    "context": CONTEXT + ["side_buy"],
    "all_single_market": LOCAL14 + CONTEXT + ["side_buy"],
    "all_with_cross": LOCAL14 + CONTEXT + CROSS + ["side_buy"],
}
XGB_PARAMS = dict(max_depth=3, n_estimators=300, learning_rate=0.03, min_child_weight=25, subsample=0.8,
                  colsample_bytree=0.7, reg_lambda=5.0, n_jobs=8, random_state=7, tree_method="hist")
TOP_FRACTIONS = (0.5, 0.33, 0.2)
EMBARGO = pd.Timedelta(days=7)


def usd_factor_features(names: list[str]) -> pd.DataFrame:
    closes = {}
    for nm in names:
        f = pd.read_csv(PANEL / f"h3_bid_{nm}.csv.gz", index_col=0, parse_dates=True)
        closes[nm] = np.log(f.close)
    wide = pd.DataFrame(closes)
    r1 = wide.diff()
    vol = r1.rolling(480, min_periods=240).std()
    out = {}
    for k in (40, 160):
        rk = (wide - wide.shift(k)) / (vol * np.sqrt(k))
        usd = rk.copy()
        for nm in names:
            if nm.replace("_PRE", "") not in USD_BASE:
                usd[nm] = -usd[nm]
        for nm in names:
            others = [o for o in names if o != nm]
            out[(nm, f"usd_factor_{k}")] = usd[others].mean(axis=1)
    frames = []
    for nm in names:
        f = pd.DataFrame({f"usd_factor_{k}_raw": out[(nm, f"usd_factor_{k}")] for k in (40, 160)})
        f["panel_name"] = nm
        frames.append(f.rename_axis("signal_time").reset_index())
    return pd.concat(frames, ignore_index=True)


def load(names: list[str]) -> pd.DataFrame:
    frames = []
    for nm in names:
        f = pd.read_csv(PANEL / f"panel_{nm}.csv.gz", parse_dates=["signal_time", "decision_time", "release_time"])
        f["panel_name"] = nm
        frames.append(f)
    df = pd.concat(frames, ignore_index=True)
    fac = usd_factor_features(names)
    df = df.merge(fac, on=["panel_name", "signal_time"], how="left")
    long_usd = ((df.side == "BUY") & df.instrument.isin(USD_BASE)) | ((df.side == "SELL") & ~df.instrument.isin(USD_BASE))
    usd_dir = np.where(long_usd, 1.0, -1.0)
    for k in (40, 160):
        df[f"usd_factor_{k}"] = usd_dir * df[f"usd_factor_{k}_raw"]
    df["side_buy"] = (df.side == "BUY").astype(int)
    df = df[df.exit_type != "CENSORED"].copy()
    df["y"] = (df.pnl_cost_atr > 0).astype(int)
    return df.sort_values("decision_time").reset_index(drop=True)


def metrics(frame: pd.DataFrame, col: str = "pnl_cost_atr") -> dict:
    p = frame[col].to_numpy()
    if len(p) == 0:
        return {"trades": 0}
    pos, neg = p[p > 0].sum(), -p[p < 0].sum()
    eq = np.cumsum(p)
    peak = np.maximum.accumulate(np.insert(eq, 0, 0.0))[1:]
    return {"trades": int(len(p)), "pf": float(pos / neg) if neg else 99.9, "net": float(p.sum()),
            "mean": float(p.mean()), "win_rate": float((p > 0).mean()), "max_dd": float(np.max(peak - eq))}


def one_position(frame: pd.DataFrame) -> pd.DataFrame:
    parts = []
    for _, g in frame.groupby("instrument"):
        parts.append(select_with_concurrency_cap(g.reset_index(drop=True), 1))
    return pd.concat(parts, ignore_index=True) if parts else frame.iloc[0:0]


def fit(model_kind: str, X: pd.DataFrame, y: pd.Series):
    if model_kind == "xgb":
        m = xgb.XGBClassifier(**XGB_PARAMS)
        m.fit(X, y)
        return m
    m = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(C=0.1, max_iter=2000))
    m.fit(X, y)
    return m


def predict(m, X: pd.DataFrame) -> np.ndarray:
    return m.predict_proba(X)[:, 1]


def evaluate_selection(test: pd.DataFrame, train_scores: np.ndarray) -> dict:
    out = {"baseline_all": metrics(test), "baseline_one_position": metrics(one_position(test))}
    for frac in TOP_FRACTIONS:
        thr = float(np.quantile(train_scores, 1.0 - frac))
        sel = test[test.score >= thr]
        out[f"top{int(frac*100)}"] = {"threshold": thr, "all": metrics(sel), "one_position": metrics(one_position(sel))}
    return out


def walk_forward(df: pd.DataFrame, features: list[str], model_kind: str, y_col: str = "y") -> tuple[pd.DataFrame, dict]:
    preds = []
    per_fold = {}
    for year in range(2019, 2027):
        start = pd.Timestamp(f"{year}-01-01", tz="UTC")
        train = df[(df.release_time < start - EMBARGO)]
        test = df[df.year == year].copy()
        if len(test) == 0:
            continue
        m = fit(model_kind, train[features], train[y_col])
        test["score"] = predict(m, test[features])
        test["train_thr"] = [float(np.quantile(predict(m, train[features]), 1 - f)) for f in TOP_FRACTIONS][0]
        tr_scores = predict(m, train[features])
        test["thr50"], test["thr33"], test["thr20"] = [float(np.quantile(tr_scores, 1 - f)) for f in TOP_FRACTIONS]
        per_fold[year] = {"train_rows": int(len(train)), "test_rows": int(len(test)),
                          "auc": float(roc_auc_score(test.y, test.score)) if test.y.nunique() > 1 else None}
        preds.append(test)
    pooled = pd.concat(preds, ignore_index=True)
    return pooled, per_fold


def summarize_pooled(pooled: pd.DataFrame) -> dict:
    out = {"auc_pooled": float(roc_auc_score(pooled.y, pooled.score)),
           "baseline_all": metrics(pooled), "baseline_one_position": metrics(one_position(pooled))}
    for frac, col in zip(TOP_FRACTIONS, ("thr50", "thr33", "thr20")):
        sel = pooled[pooled.score >= pooled[col]]
        out[f"top{int(frac*100)}"] = {"all": metrics(sel), "one_position": metrics(one_position(sel)),
                                      "by_instrument": {k: metrics(g) for k, g in sel.groupby("instrument")},
                                      "by_year": {int(k): metrics(g) for k, g in sel.groupby("year")}}
    out["baseline_by_year"] = {int(k): metrics(g) for k, g in pooled.groupby("year")}
    out["baseline_by_instrument"] = {k: metrics(g) for k, g in pooled.groupby("instrument")}
    return out


def synthetic_gate_value(df: pd.DataFrame, rng: np.random.Generator) -> dict:
    """What is a gate with AUC x worth on this outcome distribution? Mix label with noise."""
    y = df.y.to_numpy()
    res = {}
    for target in (0.52, 0.55, 0.60, 0.65, 0.70):
        best = None
        for w in np.linspace(0.0, 3.0, 61):
            score = w * y + rng.standard_normal(len(y))
            auc = roc_auc_score(y, score)
            if best is None or abs(auc - target) < abs(best[0] - target):
                best = (auc, w)
        w = best[1]
        rows = []
        for _ in range(20):
            score = w * y + rng.standard_normal(len(y))
            thr = np.quantile(score, 0.5)
            sel = df[score >= thr]
            rows.append(metrics(sel))
        res[str(target)] = {"achieved_auc": float(best[0]),
                            "top50_pf_mean": float(np.mean([r["pf"] for r in rows])),
                            "top50_mean_atr": float(np.mean([r["mean"] for r in rows]))}
    return res


def univariate_stability(modern: pd.DataFrame, pre: pd.DataFrame, features: list[str]) -> dict:
    out = {}
    dev, rec = modern[modern.year <= 2020], modern[modern.year >= 2021]
    for f in features:
        r = {}
        for nm, g in (("dev", dev), ("recent", rec), ("pre2015", pre)):
            s = g[[f, "pnl_cost_atr"]].dropna()
            r[nm] = float(s[f].rank().corr(s.pnl_cost_atr.rank())) if len(s) > 50 and s[f].nunique() > 1 else None
        vals = [v for v in r.values() if v is not None]
        r["stable"] = bool(len(vals) == 3 and (all(v > 0.02 for v in vals) or all(v < -0.02 for v in vals)))
        out[f] = r
    return out


def main() -> None:
    rng = np.random.default_rng(20260907)
    modern = load(MODERN)
    pre = load(PRE)
    report = {"rows": {"modern": int(len(modern)), "pre2015": int(len(pre))},
              "baseline_modern": {"all": metrics(modern), "one_position": metrics(one_position(modern)),
                                  "gross_all": metrics(modern, "pnl_gross_atr"),
                                  "by_instrument": {k: metrics(g) for k, g in modern.groupby("instrument")}},
              "baseline_pre2015": {"all": metrics(pre), "one_position": metrics(one_position(pre)),
                                   "by_instrument": {k: metrics(g) for k, g in pre.groupby("instrument")}}}
    print("modern baseline", report["baseline_modern"]["all"], flush=True)
    print("pre2015 baseline", report["baseline_pre2015"]["all"], flush=True)

    # A. walk-forward
    report["walk_forward"] = {}
    for fs_name, feats in FEATURE_SETS.items():
        for kind in ("xgb", "logit"):
            pooled, folds = walk_forward(modern, feats, kind)
            summ = summarize_pooled(pooled)
            summ["per_fold"] = folds
            report["walk_forward"][f"{fs_name}/{kind}"] = summ
            print(f"A {fs_name}/{kind}: AUC={summ['auc_pooled']:.3f} base PF={summ['baseline_all']['pf']:.3f} "
                  f"top50 PF={summ['top50']['all']['pf']:.3f} n={summ['top50']['all']['trades']} "
                  f"top33 PF={summ['top33']['all']['pf']:.3f} n={summ['top33']['all']['trades']} "
                  f"top20 PF={summ['top20']['all']['pf']:.3f} n={summ['top20']['all']['trades']}", flush=True)
            if fs_name == "all_with_cross" and kind == "xgb":
                pooled.to_csv(S / "wf_predictions_all_with_cross_xgb.csv.gz", index=False, compression="gzip")

    # B. reverse-time holdout
    report["reverse_time"] = {}
    for fs_name in ("local14", "all_single_market", "all_with_cross"):
        feats = FEATURE_SETS[fs_name]
        for kind in ("xgb", "logit"):
            m = fit(kind, modern[feats], modern.y)
            tr_scores = predict(m, modern[feats])
            test = pre.copy()
            test["score"] = predict(m, test[feats])
            res = {"auc": float(roc_auc_score(test.y, test.score)), **evaluate_selection(test, tr_scores)}
            for frac, key in zip(TOP_FRACTIONS, ("top50", "top33", "top20")):
                sel = test[test.score >= res[key]["threshold"]]
                res[key]["by_year"] = {int(k): metrics(g) for k, g in sel.groupby("year")}
                res[key]["by_instrument"] = {k: metrics(g) for k, g in sel.groupby("instrument")}
            if kind == "xgb":
                imp = dict(zip(feats, m.feature_importances_.tolist()))
                res["feature_importance"] = dict(sorted(imp.items(), key=lambda kv: -kv[1]))
            report["reverse_time"][f"{fs_name}/{kind}"] = res
            print(f"B {fs_name}/{kind}: AUC={res['auc']:.3f} base PF={res['baseline_all']['pf']:.3f} "
                  f"top50 PF={res['top50']['all']['pf']:.3f} n={res['top50']['all']['trades']} "
                  f"top33 PF={res['top33']['all']['pf']:.3f} n={res['top33']['all']['trades']}", flush=True)

    # C. permutation null for A (all_with_cross / xgb)
    nulls = []
    feats = FEATURE_SETS["all_with_cross"]
    for rep in range(5):
        shuffled = modern.copy()
        shuffled["y"] = shuffled.groupby(["instrument", "year"]).y.transform(lambda s: rng.permutation(s.to_numpy()))
        pooled, _ = walk_forward(shuffled, feats, "xgb")
        # economics must use the REAL outcomes with the permuted-label model's scores
        real = modern.set_index(["panel_name", "signal_time"]).pnl_cost_atr
        pooled["pnl_cost_atr"] = real.loc[list(zip(pooled.panel_name, pooled.signal_time))].to_numpy()
        pooled["y"] = (pooled.pnl_cost_atr > 0).astype(int)
        nulls.append({"auc": float(roc_auc_score(pooled.y, pooled.score)),
                      "top33_pf": metrics(pooled[pooled.score >= pooled.thr33])["pf"],
                      "top50_pf": metrics(pooled[pooled.score >= pooled.thr50])["pf"]})
        print(f"C null rep {rep}: {nulls[-1]}", flush=True)
    report["permutation_null"] = nulls

    # D. what an AUC buys
    report["synthetic_gate_value"] = synthetic_gate_value(modern, rng)
    print("D", json.dumps(report["synthetic_gate_value"]), flush=True)

    # E. univariate stability
    report["univariate_stability"] = univariate_stability(modern, pre, LOCAL14 + CONTEXT + CROSS)
    stable = [f for f, r in report["univariate_stability"].items() if r["stable"]]
    print("E stable features:", stable, flush=True)

    (S / "context_gate_experiment.json").write_text(json.dumps(report, indent=1, default=float))
    print("saved", flush=True)


if __name__ == "__main__":
    main()
