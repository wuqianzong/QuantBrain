"""M15 excursion/rejection patterns and causal historical OHLC controls."""
import argparse
import json

import numpy as np
import pandas as pd

from .backtest import ROOT, HERE, read_candles, dump, digest
from .round4 import ReturnLibrary


def classify(paths, p0, atr, upper, lower, us, ls, side):
    # shape: paths x sixteen M15 candles x (open, high, low, close)
    starts = np.arange(4) / 4
    ends = starts + .25
    origin, slope = (upper, us) if side == 1 else (lower, ls)
    line0 = side * (origin + slope * starts)
    line1 = side * (origin + slope * ends)
    extreme = side * paths[:, :4, 1 if side == 1 else 2]
    guaranteed = (extreme - np.maximum(line0, line1)).max(axis=1)
    possible = (extreme - np.minimum(line0, line1)).max(axis=1)
    pierced = guaranteed > 1e-12
    touch = guaranteed >= -.02 * atr
    c1 = paths[:, 3, 3]
    inside = (c1 < upper + us) & (c1 > lower + ls)
    failed = pierced & inside
    retreat = extreme.max(axis=1) - side * c1
    bounce = touch & inside & (side * (c1 - p0) <= -.05 * atr) & (retreat >= .10 * atr)
    result = {"one": np.ones(len(paths)), "pierce": pierced, "possible_pierce": possible > 1e-12,
              "touch": touch, "failed": failed, "bounce": bounce,
              "range_atr": (paths[:, :4, 1].max(axis=1) - paths[:, :4, 2].min(axis=1)) / atr}
    for step, label in [(7, "next1"), (15, "next3")]:
        inward = -side * (paths[:, step, 3] - c1) / atr
        for pattern in ["failed", "bounce"]:
            result[f"{pattern}_{label}_in"] = result[pattern] & (inward >= .05)
            result[f"{pattern}_{label}_out"] = result[pattern] & (inward <= -.05)
    return result


METRICS = {"pierce_rate": ("pierce", "one"), "failed_given_pierce": ("failed", "pierce"),
           "bounce_given_touch": ("bounce", "touch"), "failed_rate": ("failed", "one"),
           "possible_pierce_rate": ("possible_pierce", "one")}
for _pattern in ["failed", "bounce"]:
    for _horizon in ["next1", "next3"]:
        for _direction in ["in", "out"]:
            METRICS[f"{_pattern}_{_horizon}_{_direction}"] = (f"{_pattern}_{_horizon}_{_direction}", _pattern)


def ratios(d, cfg):
    if d.empty:
        return {"n": 0}
    cols = [f"{prefix}_{key}" for prefix in ["actual", "null"] for key in ["one", "pierce", "possible_pierce", "touch", "failed", "bounce", "range_atr"] + [f"{p}_{h}_{s}" for p in ["failed", "bounce"] for h in ["next1", "next3"] for s in ["in", "out"]]]
    table = d.groupby("block")[cols].sum()
    rng = np.random.default_rng(cfg["seed"])
    ix = rng.integers(len(table), size=(cfg["bootstrap_replicates"], len(table)))
    totals = table.sum()
    draws = {c: table[c].to_numpy()[ix].sum(axis=1) for c in cols}
    out = {"n": len(d), "blocks": len(table), "metrics": {}, "actual_mean_range_atr": float(d.actual_range_atr.mean()), "null_mean_range_atr": float(d.null_range_atr.mean())}
    for name, (num, den) in METRICS.items():
        ad, nd = totals[f"actual_{den}"], totals[f"null_{den}"]
        if ad <= 0 or nd <= 0:
            out["metrics"][name] = {"actual_denominator": float(ad), "null_expected_denominator": float(nd), "actual": None, "null": None, "ci95": None}
            continue
        a, n = totals[f"actual_{num}"] / ad, totals[f"null_{num}"] / nd
        ok = (draws[f"actual_{den}"] > 0) & (draws[f"null_{den}"] > 0)
        delta = draws[f"actual_{num}"][ok] / draws[f"actual_{den}"][ok] - draws[f"null_{num}"][ok] / draws[f"null_{den}"][ok]
        out["metrics"][name] = {"actual_denominator": float(ad), "null_expected_denominator": float(nd), "actual": float(a), "null": float(n),
                                  "difference": float(a - n), "ci95": np.quantile(delta, [.025, .975]).tolist()}
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    out = ROOT / "artifacts/eurusd_pond" / args.run_id
    out.mkdir(parents=True, exist_ok=False)
    source = ROOT / "artifacts/eurusd_pond/round5_20260920"
    cfg = json.loads((source / "random_config.json").read_text())
    cfg.update({"version": "round6-m15-rejection-2026-09-20", "input_run": str(source.relative_to(ROOT))})
    dump(out / "config.json", cfg)
    files = [HERE / n for n in ["round6.py", "test_round6.py", "ROUND6_SETUP.md", "round4.py", "backtest.py"]]
    (out / "source_snapshot").mkdir()
    for f in files:
        (out / "source_snapshot" / f.name).write_bytes(f.read_bytes())
    h1 = pd.read_csv(source / "h1.csv.gz", parse_dates=["decision_time"], float_precision="round_trip")
    events = pd.read_csv(source / "events.csv.gz", parse_dates=["decision_time"], float_precision="round_trip")
    raw_path = ROOT / "artifacts/oanda_profile5/raw/m15_bid.csv.gz"
    m = read_candles(raw_path)
    lib = ReturnLibrary(h1, cfg)
    starts = m.index.get_indexer(lib.times)
    valid = np.zeros(len(h1), bool)
    raw = np.full((len(h1), 16, 4), np.nan)
    prices = m[["open", "high", "low", "close"]].to_numpy()
    for j in np.flatnonzero(lib.valid_start):
        start = starts[j]
        if start >= 0 and start + 16 <= len(m) and np.array_equal(m.index[start:start + 16].asi8, lib.times[j].value + np.arange(16) * 900 * 10**9):
            raw[j] = prices[start:start + 16]
            valid[j] = True
    standardized = np.log(raw / lib.close[:, None, None]) / lib.sigma[:, None, None]
    rows = []
    audit = {"input_events": len(events), "missing_continuous_four_hours": 0, "insufficient_donors": 0}
    for e in events.itertuples():
        j = int(e.h1_bar)
        if not valid[j]:
            audit["missing_continuous_four_hours"] += 1
            continue
        ids = lib.donors(j)
        ids = ids[valid[ids]]
        if len(ids) < cfg["min_donors"]:
            audit["insufficient_donors"] += 1
            continue
        simulated = e.price * np.exp(standardized[ids] * lib.sigma[j])
        for side, prefix in [(1, "upper"), (-1, "lower")]:
            ident = getattr(e, f"{prefix}_id")
            actual = classify(raw[j:j + 1], e.price, e.atr, e.upper, e.lower, e.upper_slope, e.lower_slope, side)
            null = classify(simulated, e.price, e.atr, e.upper, e.lower, e.upper_slope, e.lower_slope, side)
            previous_move = side * (lib.close[j] - lib.close[j - 1]) / e.atr if j > 0 and np.isfinite(lib.returns[j]) else np.nan
            row = {"event_id": e.event_id, "decision_time": e.decision_time, "block": e.block, "year": e.year,
                   "boundary_id": ident, "boundary_kind": "trend" if ident.startswith("T") else "horizontal", "side": side,
                   "approaching": bool(previous_move >= .05), "donors": len(ids), "max_donor_end": lib.times[ids.max() + 4]}
            row.update({f"actual_{key}": float(v[0]) for key, v in actual.items()})
            row.update({f"null_{key}": float(v.mean()) for key, v in null.items()})
            rows.append(row)
    d = pd.DataFrame(rows)
    d.to_csv(out / "patterns.csv.gz", index=False)
    trend = d[d.boundary_kind == "trend"]
    result = {"trend": ratios(trend, cfg), "first_per_trendline": ratios(trend.drop_duplicates("boundary_id"), cfg),
              "horizontal": ratios(d[d.boundary_kind == "horizontal"], cfg),
              "approaching_trend": ratios(trend[trend.approaching], cfg),
              "by_side": {str(k): ratios(g, cfg) for k, g in trend.groupby("side")},
              "by_year": {str(k): ratios(g, cfg) for k, g in trend.groupby("year")}}
    dump(out / "results.json", result)
    audit.update({"side_observations": len(d), "trend_observations": len(trend), "min_donors": int(d.donors.min())})
    dump(out / "data_audit.json", audit)
    assert (d.max_donor_end <= d.decision_time).all()
    for prefix in ["actual", "null"]:
        assert (d[f"{prefix}_failed"] <= d[f"{prefix}_pierce"] + 1e-12).all()
        assert (d[f"{prefix}_bounce"] <= d[f"{prefix}_touch"] + 1e-12).all()
    dump(out / "manifest.json", {"code_hashes": {f.name: digest(f) for f in files}, "input_hashes": {n: digest(source / n) for n in ["events.csv.gz", "h1.csv.gz", "manifest.json"]}, "m15_sha256": digest(raw_path), "created_utc": str(pd.Timestamp.now(tz="UTC"))})
    print(json.dumps({"audit": audit, "trend": result["trend"], "first": result["first_per_trendline"]}, indent=2))


if __name__ == "__main__":
    main()
