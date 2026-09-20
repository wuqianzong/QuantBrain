"""Causal H4 pond probability experiment; no broker connection or orders.

Run from repository root: python -m research.eurusd_pond.backtest
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = ["ret1", "ret3", "ret6", "atr_relative", "vol14", "spread_atr",
        "hour_sin", "hour_cos", "weekday"]
POND = ["distance_upper", "distance_lower", "position", "width_atr",
        "width_change3", "atr_change3", "approach3", "touch_upper",
        "touch_lower", "dwell_upper", "dwell_lower", "reject_upper", "reject_lower"]
CLASSES = ["upper", "lower", "none"]
GEOMETRY = ["distance_upper", "distance_lower", "position", "width_atr"]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def read_candles(path):
    d = pd.read_csv(path)
    d["time"] = pd.to_datetime(d.time, utc=True)
    if d.time.duplicated().any() or not d.time.is_monotonic_increasing:
        raise ValueError(f"Duplicate/unsorted timestamps: {path}")
    if not d.complete.astype(str).str.lower().eq("true").all():
        raise ValueError(f"Incomplete source candles: {path}")
    values = d[["open", "high", "low", "close"]]
    if not np.isfinite(values).all().all() or (values <= 0).any().any():
        raise ValueError("Invalid OHLC values")
    if ((d.high < values.max(axis=1)) | (d.low > values.min(axis=1))).any():
        raise ValueError("Invalid OHLC ordering")
    return d.set_index("time")


def load_data(source):
    h = read_candles(source / "h4_bid.csv.gz")
    b, a = (read_candles(source / f"m15_{side}.csv.gz") for side in ("bid", "ask"))
    if not b.index.equals(a.index):
        raise ValueError("Bid/ask timestamp mismatch")
    m = b.add_prefix("b_").join(a.add_prefix("a_"))
    if ((m.a_open < m.b_open) | (m.a_close < m.b_close)).any():
        raise ValueError("Crossed bid/ask quotes")
    starts = h.index
    ends = starts + pd.Timedelta(hours=4)
    left = m.index.searchsorted(starts)
    right = m.index.searchsorted(ends)
    full, matches, spread = [], [], []
    for k, (l, r) in enumerate(zip(left, right)):
        seg = m.iloc[l:r]
        expected = pd.date_range(starts[k], periods=16, freq="15min")
        ok = seg.index.equals(expected)
        full.append(ok)
        if len(seg):
            reconstructed = [seg.b_open.iloc[0], seg.b_high.max(), seg.b_low.min(), seg.b_close.iloc[-1]]
            matches.append(bool(np.allclose(reconstructed, h.iloc[k][["open", "high", "low", "close"]].to_numpy(float), atol=1e-8, rtol=0)))
            spread.append(float(seg.a_close.iloc[-1] - seg.b_close.iloc[-1]))
        else:
            matches.append(False)
            spread.append(np.nan)
    h["full"] = np.array(full) & np.array(matches)
    h["spread"] = spread
    h["left"], h["right"] = left, right
    h["decision_time"] = ends
    audit = {
        "h4_count": len(h), "m15_count": len(m),
        "first_h4": str(starts[0]), "last_h4": str(starts[-1]),
        "complete_m15_groups": int(sum(full)), "ohlc_matching_groups": int(sum(matches)),
        "usable_groups": int(h.full.sum()),
        "h4_start_utc_hours": sorted(set(starts.hour.tolist())),
        "native_alignment": "source native H4 starts; end=start+4h; require exact 16 M15 timestamps and bid OHLC parity",
        "source_hashes": {p.name: digest(p) for p in [source / "h4_bid.csv.gz", source / "m15_bid.csv.gz", source / "m15_ask.csv.gz"]},
    }
    return h, m, audit


def wilder_atr(h, n):
    previous = h.close.shift()
    tr = pd.concat([h.high - h.low, (h.high - previous).abs(), (h.low - previous).abs()], axis=1).max(axis=1)
    out = np.full(len(h), np.nan)
    if len(h) >= n:
        out[n - 1] = tr.iloc[:n].mean()
        for i in range(n, len(h)):
            out[i] = (out[i - 1] * (n - 1) + tr.iloc[i]) / n
    return pd.Series(out, index=h.index)


def features(h, cfg):
    f = pd.DataFrame(index=h.index)
    f["bar_id"] = np.arange(len(h))
    f["decision_time"] = h.decision_time
    f["upper"] = h.high.shift().rolling(cfg["window"]).max()
    f["lower"] = h.low.shift().rolling(cfg["window"]).min()
    f["atr"] = atr = wilder_atr(h, cfg["atr_period"])
    width = f.upper - f.lower
    for n in [1, 3, 6]:
        f[f"ret{n}"] = (h.close - h.close.shift(n)) / atr
    f["atr_relative"] = atr / h.close
    f["vol14"] = np.log(h.close).diff().rolling(14).std()
    f["spread_atr"] = h.spread / atr
    f["hour_sin"] = np.sin(2 * np.pi * h.decision_time.dt.hour / 24)
    f["hour_cos"] = np.cos(2 * np.pi * h.decision_time.dt.hour / 24)
    f["weekday"] = h.decision_time.dt.dayofweek
    f["distance_upper"] = (f.upper - h.close) / atr
    f["distance_lower"] = (h.close - f.lower) / atr
    f["position"] = (h.close - f.lower) / width
    f["width_atr"] = width / atr
    f["width_change3"] = width / width.shift(3) - 1
    f["atr_change3"] = atr / atr.shift(3) - 1
    f["approach3"] = f.position - f.position.shift(3)
    for col in ["touch_upper", "touch_lower", "dwell_upper", "dwell_lower", "reject_upper", "reject_lower"]:
        f[col] = 0.0
    for lag in range(cfg["touch_lookback"]):
        hi, lo, cl = h.high.shift(lag), h.low.shift(lag), h.close.shift(lag)
        near_u = (hi - f.upper).abs() <= cfg["touch_atr"] * atr
        near_l = (lo - f.lower).abs() <= cfg["touch_atr"] * atr
        f["touch_upper"] += near_u.astype(float)
        f["touch_lower"] += near_l.astype(float)
        f["dwell_upper"] += ((cl - f.upper).abs() <= cfg["touch_atr"] * atr).astype(float)
        f["dwell_lower"] += ((cl - f.lower).abs() <= cfg["touch_atr"] * atr).astype(float)
        f["reject_upper"] += ((hi - cl) / atr).where(near_u, 0)
        f["reject_lower"] += ((cl - lo) / atr).where(near_l, 0)
    for side in ["upper", "lower"]:
        f[f"reject_{side}"] /= f[f"touch_{side}"].clip(lower=1)
    # Preserve the time grid; exclude samples whose recent input history has coverage issues.
    f["eligible"] = (h.full.rolling(cfg["window"] + 1).sum().eq(cfg["window"] + 1)
                      & (h.close > f.lower) & (h.close < f.upper)
                      & (f.bar_id >= cfg["warmup"]) & (atr > 0)
                      & np.isfinite(f[BASE + POND]).all(axis=1))
    return f


def first_cross(seg, upper, lower):
    up, down = seg.b_high.to_numpy() > upper, seg.b_low.to_numpy() < lower
    hits = np.flatnonzero(up | down)
    if not len(hits):
        return 2
    k = hits[0]
    # Opening gap gives ordering even if both extremes subsequently cross.
    if seg.b_open.iloc[k] > upper:
        return 0
    if seg.b_open.iloc[k] < lower:
        return 1
    return -1 if up[k] and down[k] else (0 if up[k] else 1)


def labels(h, m, f, cfg):
    records = []
    horizon = cfg["horizon"]
    for i in np.flatnonzero(f.eligible):
        row = {"bar_id": int(i), "label": -2, "reason": "censored"}
        if i + horizon >= len(h):
            records.append(row)
            continue
        end = i + horizon
        row["label_end"] = h.decision_time.iloc[end]
        if not h.full.iloc[i + 1:end + 1].all():
            row["reason"] = "future_coverage"
        else:
            start_m, end_m = int(h.left.iloc[i + 1]), int(h.right.iloc[end])
            # Use only audited H4 groups, excluding any extra observations in long gaps.
            segments = [m.iloc[int(h.left.iloc[k]):int(h.right.iloc[k])] for k in range(i + 1, end + 1)]
            lab = 2
            for seg in segments:
                lab = first_cross(seg, f.upper.iloc[i], f.lower.iloc[i])
                if lab != 2:
                    break
            row.update(label=lab, reason="ambiguous" if lab == -1 else "resolved",
                       entry_m15=start_m, exit_m15=end_m - 1,
                       entry_time=m.index[start_m], exit_time=m.index[end_m - 1] + pd.Timedelta(minutes=15),
                       entry_bid=float(m.b_open.iloc[start_m]), entry_ask=float(m.a_open.iloc[start_m]),
                       exit_bid=float(m.b_close.iloc[end_m - 1]), exit_ask=float(m.a_close.iloc[end_m - 1]))
        records.append(row)
    return pd.DataFrame(records)


def loss(y, p):
    return -np.log(np.clip(p[np.arange(len(y)), y], 1e-12, 1))


def scores(y, p):
    return {"n": len(y), "log_loss": float(loss(y, p).mean()),
            "brier": float(((p - np.eye(3)[y]) ** 2).sum(axis=1).mean()),
            "accuracy": float((p.argmax(axis=1) == y).mean())}


def walk_forward(d, cfg):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    predictions, folds, coefficients = [], [], []
    for year in range(cfg["first_test_year"], cfg["last_test_year"] + 1):
        start, stop = pd.Timestamp(f"{year}-01-01", tz="UTC"), pd.Timestamp(f"{year + 1}-01-01", tz="UTC")
        train = d[(d.decision_time < start) & (d.label_end < start) & (d.label >= 0)]
        test = d[(d.decision_time >= start) & (d.decision_time < stop) & (d.label >= -1)].copy()
        if len(test) == 0:
            continue
        if len(train) < 200 or train.label.nunique() != 3:
            raise ValueError("Insufficient training classes")
        frequency = np.bincount(train.label.astype(int), minlength=3) / len(train)
        for j in range(3):
            test[f"frequency_{j}"] = frequency[j]
        for name, cols in [("base", BASE), ("geometry", BASE + GEOMETRY), ("pond", BASE + POND)]:
            model = make_pipeline(StandardScaler(), LogisticRegression(C=cfg["logistic_C"], max_iter=2000, solver="lbfgs"))
            model.fit(train[cols], train.label.astype(int))
            p = model.predict_proba(test[cols])
            if not np.array_equal(model[-1].classes_, [0, 1, 2]):
                raise ValueError("Class ordering")
            for j in range(3):
                test[f"{name}_{j}"] = p[:, j]
            for j in range(3):
                coefficients.extend({"year": year, "model": name, "class": CLASSES[j], "feature": c, "standardized_coefficient": float(v)} for c, v in zip(cols, model[-1].coef_[j]))
        test["year"] = year
        resolved = test[test.label >= 0]
        fold = {"year": year, "train_n": len(train), "test_n": len(resolved), "ambiguous_n": int((test.label == -1).sum()), "max_train_label_end": str(train.label_end.max())}
        for name in ["frequency", "base", "geometry", "pond"]:
            fold[name] = scores(resolved.label.to_numpy(int), resolved[[f"{name}_{j}" for j in range(3)]].to_numpy())
        folds.append(fold)
        predictions.append(test)
        print(f"{year}: train={len(train)}, test={len(resolved)}, base={fold['base']['log_loss']:.4f}, pond={fold['pond']['log_loss']:.4f}", flush=True)
    return pd.concat(predictions, ignore_index=True), folds, coefficients


def bootstrap(d, cfg, reference="base"):
    y = d.label.to_numpy(int)
    delta = loss(y, d[[f"{reference}_{j}" for j in range(3)]].to_numpy()) - loss(y, d[[f"pond_{j}" for j in range(3)]].to_numpy())
    epoch = d.decision_time.min().normalize()
    group = ((d.decision_time - epoch).dt.total_seconds() // (86400 * cfg["bootstrap_block_calendar_days"])).to_numpy(int)
    groups = pd.DataFrame({"g": group, "delta": delta}).groupby("g").delta.agg(["sum", "count"])
    rng = np.random.default_rng(cfg["seed"])
    ix = rng.integers(0, len(groups), size=(cfg["bootstrap_replicates"], len(groups)))
    means = groups["sum"].to_numpy()[ix].sum(axis=1) / groups["count"].to_numpy()[ix].sum(axis=1)
    return {"reference": reference, "reference_minus_pond_log_loss": float(delta.mean()), "ci95": np.quantile(means, [.025, .975]).tolist(),
            "blocks": len(groups), "method": "paired resampling of fixed 28-calendar-day blocks; conditional on fitted historical folds"}


def trades(pred, cfg):
    records, summaries = [], {}
    for name in ["base", "geometry", "pond"]:
        until = pd.Timestamp.min.tz_localize("UTC")
        for row in pred.sort_values("decision_time").itertuples():
            if row.decision_time < until or row.entry_time - row.decision_time > pd.Timedelta(minutes=cfg["max_entry_delay_minutes"]):
                continue
            up, down = getattr(row, f"{name}_0"), getattr(row, f"{name}_1")
            if max(up, down) < cfg["trade_probability"] or abs(up - down) < cfg["trade_direction_margin"]:
                continue
            direction = 1 if up > down else -1
            spread_pnl = ((row.exit_bid - row.entry_ask) if direction == 1 else (row.entry_bid - row.exit_ask)) / .0001
            records.append({"model": name, "decision_time": row.decision_time, "entry_time": row.entry_time,
                            "exit_time": row.exit_time, "direction": direction, "year": row.year,
                            "pips_after_spread": spread_pnl,
                            "pips_after_slippage": spread_pnl - 2 * cfg["trade_slippage_pips_per_side"],
                            "pips_stress": spread_pnl - 2 * cfg["trade_stress_slippage_pips_per_side"]})
            until = row.exit_time
        part = [r for r in records if r["model"] == name]
        pnl = np.array([r["pips_after_slippage"] for r in part])
        equity = np.r_[0, pnl.cumsum()]
        summaries[name] = {"trades": len(part), "pips_after_spread": float(sum(r["pips_after_spread"] for r in part)),
                           "pips_after_slippage": float(pnl.sum()), "pips_stress": float(sum(r["pips_stress"] for r in part)),
                           "win_rate": float((pnl > 0).mean()) if len(pnl) else None,
                           "profit_factor": float(pnl[pnl > 0].sum() / -pnl[pnl < 0].sum()) if (pnl < 0).any() else None,
                           "realized_drawdown_pips": float((np.maximum.accumulate(equity) - equity).max()),
                           "financing_included": False, "note": "fixed 6-H4 hold; one position; no account return claim; realized drawdown understates intratrade exposure"}
    return records, summaries


def analyze(pred, folds, cfg):
    resolved = pred[pred.label >= 0].copy()
    result = {"folds": folds, "overall": {}, "bootstrap": bootstrap(resolved, cfg), "geometry_bootstrap": bootstrap(resolved, cfg, "geometry")}
    for name in ["frequency", "base", "geometry", "pond"]:
        result["overall"][name] = scores(resolved.label.to_numpy(int), resolved[[f"{name}_{j}" for j in range(3)]].to_numpy())
    result["nonoverlap_phases"] = []
    for phase in range(cfg["horizon"]):
        sub = resolved[resolved.bar_id % cfg["horizon"] == phase]
        result["nonoverlap_phases"].append({"phase": phase, **bootstrap(sub, cfg), "geometry_comparison": bootstrap(sub, cfg, "geometry")})
    result["ambiguous_sensitivity"] = {}
    for lab in [0, 1]:
        y = pred.label.where(pred.label >= 0, lab).to_numpy(int)
        result["ambiguous_sensitivity"][CLASSES[lab]] = {name: float((loss(y, pred[[f"{name}_{j}" for j in range(3)]].to_numpy()) - loss(y, pred[[f"pond_{j}" for j in range(3)]].to_numpy())).mean()) for name in ["base", "geometry"]}
    # Descriptive bins fixed independently of observed outcomes; no causal interpretation.
    resolved["width_bin"] = pd.cut(resolved.width_atr, [0, 2, 3, 4, 6, np.inf], right=False).astype(str)
    resolved["compression"] = np.where(resolved.width_change3 < -.05, "shrinking_gt5pct", np.where(resolved.width_change3 > .05, "expanding_gt5pct", "stable"))
    resolved["exit"] = resolved.label != 2
    result["width_descriptive"] = resolved.groupby("width_bin").exit.agg(["count", "mean"]).reset_index().to_dict("records")
    result["compression_descriptive"] = resolved.groupby("compression").exit.agg(["count", "mean"]).reset_index().to_dict("records")
    calibration = []
    for name in ["base", "geometry", "pond"]:
        for j in range(3):
            p = resolved[f"{name}_{j}"]
            frame = pd.DataFrame({"bucket": np.minimum((p * 10).astype(int), 9), "predicted": p, "observed": (resolved.label == j).astype(int)})
            for bucket, group in frame.groupby("bucket"):
                calibration.append({"model": name, "class": CLASSES[j], "bucket": int(bucket), "n": len(group), "predicted": float(group.predicted.mean()), "observed": float(group.observed.mean())})
    result["calibration"] = calibration
    result["positive_years"] = sum(f["pond"]["log_loss"] < f["base"]["log_loss"] for f in folds)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=HERE / "round1.json")
    parser.add_argument("--run-id", default=pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%SZ"))
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text())
    out = ROOT / "artifacts" / "eurusd_pond" / args.run_id
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "config.json", cfg)
    h, m, audit = load_data(ROOT / cfg["source"])
    print(json.dumps(audit, ensure_ascii=False), flush=True)
    f = features(h, cfg)
    lab = labels(h, m, f, cfg)
    d = f.reset_index(drop=True).merge(lab, on="bar_id", how="inner")
    audit["sample_reasons"] = d.reason.value_counts().to_dict()
    audit["eligible_fraction"] = float(f.eligible.mean())
    dump(out / "data_audit.json", audit)
    d.to_csv(out / "dataset.csv.gz", index=False)
    pred, folds, coeff = walk_forward(d, cfg)
    pred.to_csv(out / "predictions.csv.gz", index=False)
    pd.DataFrame(coeff).to_csv(out / "coefficients.csv", index=False)
    result = analyze(pred, folds, cfg)
    trade_rows, result["execution_diagnostic"] = trades(pred, cfg)
    pd.DataFrame(trade_rows).to_csv(out / "trades.csv", index=False)
    dump(out / "results.json", result)
    import sklearn
    import scipy
    code_files = [HERE / "backtest.py", HERE / "test_backtest.py", HERE / "PROTOCOL.md", args.config]
    manifest = {"created_utc": str(pd.Timestamp.now(tz="UTC")), "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                "code_hashes": {str(p.relative_to(ROOT)): digest(p) for p in code_files if p.exists()},
                "source_hashes": audit["source_hashes"], "python": platform.python_version(),
                "numpy": np.__version__, "pandas": pd.__version__, "sklearn": sklearn.__version__, "scipy": scipy.__version__,
                "note": "local source hashes identify uncommitted research; all historical test data already exposed to other project research"}
    dump(out / "manifest.json", manifest)
    print(json.dumps({"overall": result["overall"], "bootstrap": result["bootstrap"], "execution_diagnostic": result["execution_diagnostic"]}, indent=2), flush=True)
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
