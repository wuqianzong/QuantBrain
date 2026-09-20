"""Frozen round-two event study and matched displaced-level controls."""
from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from .backtest import ROOT, HERE, digest, dump, features, load_data

GEOM = ["distance", "width_atr", "direction_ret1", "direction_ret3", "direction_ret6",
        "atr_relative", "vol14", "spread_atr", "hour_sin", "hour_cos", "weekday", "side"]
DYNAMIC = ["width_change3", "atr_change3", "direction_approach3", "touch_target", "touch_other",
           "dwell_target", "dwell_other", "reject_target", "reject_other"]
CLASS_NAMES = ["untouched", "continuation", "rejection", "unresolved"]
MODEL_NAMES = ["frequency", "geometry_lr", "dynamic_lr", "geometry_hgb", "dynamic_hgb"]


def event_label(high, low, close, level, side, atr, cfg):
    """Price arrays start after the H4 decision; no intrabar sequence assumed."""
    n = cfg["touch_h4_horizon"] * 16
    touch = np.flatnonzero(high[:n] >= level if side == 1 else low[:n] <= level)
    if not len(touch):
        return 0, -1, False
    first = int(touch[0])
    path = side * (close[first:first + cfg["post_touch_m15_closes"]] - level) / atr
    if len(path) != cfg["post_touch_m15_closes"]:
        raise ValueError("Insufficient post-touch closes")
    crossed = np.flatnonzero(np.abs(path) >= cfg["response_distance_atr"])
    if not len(crossed):
        return 3, first, False
    step = int(crossed[0])
    return (1 if path[step] > 0 else 2), first, step == 0


def dataset(h, m, f, cfg):
    records = []
    exclusion = {"tail_h4_decisions": 0, "future_coverage_h4_decisions": 0}
    horizon = cfg["required_future_h4"]
    high, low, close = (m[f"b_{c}"].to_numpy() for c in ["high", "low", "close"])
    for i in np.flatnonzero(f.eligible):
        if i + horizon >= len(h):
            exclusion["tail_h4_decisions"] += 1
            continue
        if not h.full.iloc[i + 1:i + horizon + 1].all():
            exclusion["future_coverage_h4_decisions"] += 1
            continue
        ix = np.concatenate([np.arange(int(h.left.iloc[j]), int(h.right.iloc[j])) for j in range(i + 1, i + horizon + 1)])
        row, price = f.iloc[i], float(h.close.iloc[i])
        for side in [1, -1]:
            target, other = ("upper", "lower") if side == 1 else ("lower", "upper")
            dist = side * (row[target] - price) / row.atr
            for offset in [0.] + cfg["control_offsets_atr"]:
                distance = dist + offset
                if not cfg["min_distance_atr"] <= distance <= cfg["max_distance_atr"]:
                    continue
                level = price + side * distance * row.atr
                label, touch, immediate = event_label(high[ix], low[ix], close[ix], level, side, row.atr, cfg)
                item = {"bar_id": int(i), "decision_time": row.decision_time,
                        "label_end": h.decision_time.iloc[i + horizon], "side": side,
                        "kind": "real" if offset == 0 else "control", "offset": offset,
                        "level": level, "atr": row.atr, "distance": distance,
                        "label": label, "touch_m15_offset": touch, "immediate_response": immediate,
                        "log_atr_relative": float(np.log(row.atr_relative))}
                for key in ["width_atr", "atr_relative", "vol14", "spread_atr", "hour_sin", "hour_cos", "weekday", "width_change3", "atr_change3"]:
                    item[key] = row[key]
                for n in [1, 3, 6]:
                    item[f"direction_ret{n}"] = side * row[f"ret{n}"]
                item["direction_approach3"] = side * row.approach3
                for field in ["touch", "dwell", "reject"]:
                    item[f"{field}_target"] = row[f"{field}_{target}"]
                    item[f"{field}_other"] = row[f"{field}_{other}"]
                records.append(item)
    d = pd.DataFrame(records)
    d["event_id"] = np.arange(len(d))
    d["year"] = d.decision_time.dt.year
    d["block"] = ((d.decision_time - pd.Timestamp(cfg["matching_epoch"])).dt.total_seconds() // (86400 * cfg["match_block_days"])).astype(int)
    return d, exclusion


def match_controls(d, cfg):
    """Only pre-outcome columns affect pairing; outcomes are attached afterwards."""
    covars = list(cfg["match_calipers"])
    scales = np.array(list(cfg["match_calipers"].values()))
    pairs = []
    for (year, block, side), group in d.groupby(["year", "block", "side"], sort=True):
        if not cfg["first_test_year"] <= year <= cfg["last_test_year"]:
            continue
        real, control = group[group.kind == "real"], group[group.kind == "control"]
        if real.empty or control.empty:
            continue
        tree = cKDTree(control[covars].to_numpy() / scales)
        distance, nearest = tree.query(real[covars].to_numpy() / scales, p=np.inf, distance_upper_bound=1.000000001)
        for r, dist, c in zip(real.event_id, distance, nearest):
            if not np.isfinite(dist):
                continue
            pairs.append({"real_id": int(r), "control_id": int(control.event_id.iloc[c]),
                          "match_distance": float(dist), "block": int(block), "year": int(year), "side": int(side)})
    return pd.DataFrame(pairs)


def compare_matches(d, pairs, cfg):
    lookup = d.set_index("event_id")
    real = lookup.loc[pairs.real_id].reset_index(drop=True)
    control = lookup.loc[pairs.control_id].reset_index(drop=True)
    balance = {}
    for c, tolerance in cfg["match_calipers"].items():
        diff = real[c].to_numpy() - control[c].to_numpy()
        pooled = np.sqrt((real[c].var() + control[c].var()) / 2)
        assert np.abs(diff).max() <= tolerance + 1e-8
        balance[c] = {"real_mean": float(real[c].mean()), "control_mean": float(control[c].mean()),
                      "mean_difference": float(diff.mean()), "mean_absolute_difference": float(np.abs(diff).mean()),
                      "max_absolute_difference": float(np.abs(diff).max()), "standardized_mean_difference": float(diff.mean() / pooled) if pooled > 0 else None}
    counts = pd.DataFrame({"block": pairs.block, "n": 1})
    for prefix, frame in [("real", real), ("control", control)]:
        counts[f"{prefix}_touch"] = (frame.label != 0).astype(int)
        counts[f"{prefix}_rejection"] = (frame.label == 2).astype(int)
        counts[f"{prefix}_continuation"] = (frame.label == 1).astype(int)
        counts[f"{prefix}_unresolved"] = (frame.label == 3).astype(int)
    groups = counts.groupby("block").sum()
    rng = np.random.default_rng(cfg["seed"])
    choices = rng.integers(0, len(groups), size=(cfg["bootstrap_replicates"], len(groups)))
    totals = {k: groups[k].to_numpy()[choices].sum(axis=1) for k in groups}
    metrics = {}
    for name, numerator, denominator in [("touch_rate", "touch", "n"), ("unconditional_rejection", "rejection", "n"),
                                          ("conditional_rejection", "rejection", "touch"), ("conditional_continuation", "continuation", "touch")]:
        rates, boot = {}, {}
        for prefix in ["real", "control"]:
            num = f"{prefix}_{numerator}"
            den = "n" if denominator == "n" else f"{prefix}_{denominator}"
            rates[prefix] = float(counts[num].sum() / counts[den].sum())
            boot[prefix] = totals[num] / totals[den]
        metrics[name] = {**rates, "real_minus_control": rates["real"] - rates["control"],
                         "ci95": np.quantile(boot["real"] - boot["control"], [.025, .975]).tolist()}
    annual = []
    for year in sorted(pairs.year.unique()):
        select = pairs.year == year
        rr, cc = real.loc[select], control.loc[select]
        annual.append({"year": int(year), "n": int(select.sum()),
                       "real_rejection_given_touch": float((rr.label == 2).sum() / (rr.label != 0).sum()),
                       "control_rejection_given_touch": float((cc.label == 2).sum() / (cc.label != 0).sum())})
    eligible_real = d[(d.kind == "real") & d.year.between(cfg["first_test_year"], cfg["last_test_year"])]
    return {"pairs": len(pairs), "eligible_real": len(eligible_real), "retention": len(pairs) / len(eligible_real),
            "unique_controls": int(pairs.control_id.nunique()), "max_control_reuse": int(pairs.control_id.value_counts().max()),
            "blocks": len(groups), "balance": balance, "metrics": metrics, "annual": annual,
            "matched_real_label_counts": real.label.value_counts().sort_index().to_dict(),
            "matched_control_label_counts": control.label.value_counts().sort_index().to_dict()}


def chronological_train(d, year):
    cut = pd.Timestamp(f"{year}-01-01", tz="UTC")
    return d[(d.decision_time < cut) & (d.label_end < cut)]


def score(y, p):
    return {"n": len(y), "log_loss": float(-np.log(np.clip(p[np.arange(len(y)), y], 1e-12, 1)).mean()),
            "brier": float(((p - np.eye(4)[y]) ** 2).sum(axis=1).mean()),
            "accuracy": float((p.argmax(axis=1) == y).mean())}


def predict(d, cfg):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    real = d[d.kind == "real"].copy()
    folds, predictions = [], []
    for year in range(cfg["first_test_year"], cfg["last_test_year"] + 1):
        train = chronological_train(real, year)
        test = real[real.year == year].copy()
        if test.empty:
            continue
        if sorted(train.label.unique()) != [0, 1, 2, 3]:
            raise ValueError("Missing training class")
        fold = {"year": year, "train_n": len(train), "test_n": len(test), "train_label_end_max": str(train.label_end.max()), "scores": {}}
        prior = np.bincount(train.label, minlength=4) / len(train)
        for j in range(4):
            test[f"frequency_{j}"] = prior[j]
        for kind in ["lr", "hgb"]:
            for group, cols in [("geometry", GEOM), ("dynamic", GEOM + DYNAMIC)]:
                name = f"{group}_{kind}"
                if kind == "lr":
                    model = make_pipeline(StandardScaler(), LogisticRegression(C=cfg["logistic_C"], max_iter=3000))
                else:
                    model = HistGradientBoostingClassifier(max_iter=cfg["hgb_max_iter"], max_leaf_nodes=cfg["hgb_max_leaf_nodes"],
                              min_samples_leaf=cfg["hgb_min_samples_leaf"], learning_rate=cfg["hgb_learning_rate"],
                              l2_regularization=cfg["hgb_l2_regularization"], early_stopping=False, random_state=cfg["seed"])
                model.fit(train[cols], train.label)
                assert np.array_equal(model.classes_, [0, 1, 2, 3])
                p = model.predict_proba(test[cols])
                for j in range(4):
                    test[f"{name}_{j}"] = p[:, j]
        for name in MODEL_NAMES:
            fold["scores"][name] = score(test.label.to_numpy(int), test[[f"{name}_{j}" for j in range(4)]].to_numpy())
        predictions.append(test)
        folds.append(fold)
        print(f"{year} train={len(train)} test={len(test)} " + " ".join(f"{k}={v['log_loss']:.4f}" for k, v in fold["scores"].items()), flush=True)
    return pd.concat(predictions, ignore_index=True), folds


def prediction_summary(pred, folds, cfg):
    y = pred.label.to_numpy(int)
    summary = {"folds": folds, "overall": {}, "dynamic_increment": {}}
    for name in MODEL_NAMES:
        p = pred[[f"{name}_{j}" for j in range(4)]].to_numpy()
        summary["overall"][name] = score(y, p)
    for kind in ["lr", "hgb"]:
        geo = pred[[f"geometry_{kind}_{j}" for j in range(4)]].to_numpy()
        dyn = pred[[f"dynamic_{kind}_{j}" for j in range(4)]].to_numpy()
        diff = np.log(np.clip(dyn[np.arange(len(y)), y], 1e-12, 1)) - np.log(np.clip(geo[np.arange(len(y)), y], 1e-12, 1))
        groups = pd.DataFrame({"block": pred.block, "delta": diff}).groupby("block").delta.agg(["sum", "count"])
        rng = np.random.default_rng(cfg["seed"])
        ix = rng.integers(0, len(groups), size=(cfg["bootstrap_replicates"], len(groups)))
        means = groups["sum"].to_numpy()[ix].sum(axis=1) / groups["count"].to_numpy()[ix].sum(axis=1)
        summary["dynamic_increment"][kind] = {"geometry_minus_dynamic_log_loss": float(diff.mean()),
                                             "ci95": np.quantile(means, [.025, .975]).tolist(),
                                             "positive_years": sum(f["scores"][f"dynamic_{kind}"]["log_loss"] < f["scores"][f"geometry_{kind}"]["log_loss"] for f in folds)}
    # Conditional diagnostics reuse the frozen four-class probabilities; no refitting.
    touched = pred.label != 0
    conditional = {}
    for name in MODEL_NAMES:
        sub = pred.loc[touched]
        p = sub[[f"{name}_{j}" for j in [1, 2, 3]]].to_numpy()
        p /= p.sum(axis=1, keepdims=True)
        truth = sub.label.to_numpy(int) - 1
        conditional[name] = {"n": len(sub), "conditional_log_loss": float(-np.log(np.clip(p[np.arange(len(sub)), truth], 1e-12, 1)).mean())}
    summary["conditional_on_touch_descriptive"] = conditional
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default=pd.Timestamp.now(tz="UTC").strftime("round2_%Y%m%dT%H%M%SZ"))
    args = parser.parse_args()
    cfg = json.loads((HERE / "round2.json").read_text())
    base_cfg = json.loads((ROOT / cfg["round1_config"]).read_text())
    out = ROOT / "artifacts" / "eurusd_pond" / args.run_id
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "config.json", cfg)
    dump(out / "feature_config.json", base_cfg)
    sources = [HERE / n for n in ["backtest.py", "round1.json", "round2.py", "round2.json", "ROUND2_SETUP.md", "test_round2.py"]]
    # Preserve the exact experimental contract and implementation before results.
    (out / "source_snapshot").mkdir()
    for p in sources:
        (out / "source_snapshot" / p.name).write_bytes(p.read_bytes())
    h, m, audit = load_data(ROOT / base_cfg["source"])
    f = features(h, base_cfg)
    d, exclusions = dataset(h, m, f, cfg)
    d.to_csv(out / "events.csv.gz", index=False)
    audit["exclusions"] = exclusions
    audit["event_counts"] = d.groupby(["kind", "label"]).size().rename("n").reset_index().to_dict("records")
    audit["immediate_responses"] = d[d.immediate_response].kind.value_counts().to_dict()
    dump(out / "data_audit.json", audit)
    print(f"Events: {len(d)}; {audit['event_counts']}", flush=True)
    pairs = match_controls(d, cfg)
    pairs.to_csv(out / "matched_pairs.csv", index=False)
    matched = compare_matches(d, pairs, cfg)
    dump(out / "matched_results.json", matched)
    print("Matched: " + json.dumps({"pairs": matched["pairs"], "retention": matched["retention"], "primary": matched["metrics"]["conditional_rejection"]}), flush=True)
    pred, folds = predict(d, cfg)
    pred.to_csv(out / "predictions.csv.gz", index=False)
    summary = prediction_summary(pred, folds, cfg)
    dump(out / "prediction_results.json", summary)
    import sklearn
    import scipy
    dump(out / "manifest.json", {"created_utc": str(pd.Timestamp.now(tz="UTC")),
         "source_hashes": audit["source_hashes"], "code_hashes": {p.name: digest(p) for p in sources},
         "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
         "scipy": scipy.__version__, "sklearn": sklearn.__version__, "config_hash": digest(out / "config.json")})
    print(json.dumps({"overall": summary["overall"], "dynamic_increment": summary["dynamic_increment"]}, indent=2), flush=True)
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
