"""Causal historical-block nulls for the same H4-line/H1 ponds."""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd
from scipy.special import ndtr

from .backtest import HERE, ROOT, dump, digest

CLASS_NAMES = ["inside", "touch", "time_only_sufficient", "price_only_sufficient", "both_sufficient", "joint_required", "collapse"]
NULLS = ["past_blocks", "symmetric_blocks", "gaussian", "actual_amplitude_random_sign"]


class ReturnLibrary:
    def __init__(self, h1, cfg):
        self.cfg = cfg
        self.times = pd.DatetimeIndex(h1.decision_time)
        self.close = h1.close.to_numpy(float)
        full = h1.full.to_numpy(bool)
        gaps = np.r_[False, np.diff(self.times.asi8) == 3600 * 10**9]
        self.returns = np.r_[np.nan, np.diff(np.log(self.close))]
        good = gaps & full & np.r_[False, full[:-1]]
        self.returns[~good] = np.nan
        self.sigma = pd.Series(self.returns).rolling(cfg["volatility_lookback_h1"], min_periods=cfg["volatility_min_valid_returns"]).std(ddof=1).to_numpy()
        horizon = cfg["path_h1_steps"]
        n = len(h1) - horizon
        self.blocks = np.column_stack([self.returns[s:s + n] for s in range(1, horizon + 1)])
        self.valid_start = np.isfinite(self.blocks).all(axis=1) & np.isfinite(self.sigma[:n]) & (self.sigma[:n] > 0)
        self.z = np.full_like(self.blocks, np.nan)
        self.z[self.valid_start] = self.blocks[self.valid_start] / self.sigma[:n][self.valid_start, None]
        self.by_hour = {hour: np.flatnonzero(self.valid_start & (self.times[:n].hour == hour)) for hour in range(24)}

    def donors(self, j):
        earliest = self.times.searchsorted(self.times[j] - pd.Timedelta(days=self.cfg["donor_lookback_calendar_days"]))
        pool = self.by_hour[self.times[j].hour]
        return pool[(pool >= earliest) & (pool + self.cfg["path_h1_steps"] <= j)]

    def paths(self, j, donor_ids):
        return self.close[j] * np.exp(np.cumsum(self.z[donor_ids] * self.sigma[j], axis=1))


def endpoint_codes(prices, p0, u0, l0, u1, l1):
    prices = np.atleast_1d(np.asarray(prices, dtype=float))
    code = np.full(len(prices), 0, dtype=int)
    if l1 >= u1:
        return np.full(len(prices), 6, dtype=int)
    code[(prices == l1) | (prices == u1)] = 1
    for side in [1, -1]:
        selected = prices > u1 if side == 1 else prices < l1
        if not selected.any():
            continue
        old = u0 if side == 1 else l0
        new = u1 if side == 1 else l1
        time_alone = side * (p0 - new) > 0
        price_alone = side * (prices[selected] - old) > 0
        code[selected] = np.where(price_alone, 4 if time_alone else 3, 2 if time_alone else 5)
    return code


def gaussian_inside(p0, l1, u1, scale):
    if l1 >= u1 or u1 <= 0:
        return 0.
    if scale <= 0:
        return float(l1 < p0 < u1)
    lo = np.log(l1 / p0) / scale if l1 > 0 else -np.inf
    hi = np.log(u1 / p0) / scale
    return float(ndtr(hi) - ndtr(lo))


def path_retention(paths, upper, lower):
    inside = (paths >= lower) & (paths <= upper) & (upper > lower)
    return inside.all(axis=1), inside[:, -1]


def build_comparisons(events, h1, cfg):
    lib = ReturnLibrary(h1, cfg)
    selected = events[(events.kind != "horizontal_only") & events.next_h1_available].copy()
    exclusions = {"input_mixed_next_H1_available": len(selected), "invalid_volatility": 0, "insufficient_past_donors": 0}
    rows = []
    for e in selected.itertuples():
        j = int(e.h1_bar)
        assert lib.times[j] == e.decision_time
        assert lib.times[j + 1] - lib.times[j] == pd.Timedelta(hours=1)
        np.testing.assert_allclose(lib.close[j], e.price, rtol=0, atol=1e-12)
        if not np.isfinite(lib.sigma[j]) or lib.sigma[j] <= 0:
            exclusions["invalid_volatility"] += 1
            continue
        donors = lib.donors(j)
        if len(donors) < cfg["min_donors"]:
            exclusions["insufficient_past_donors"] += 1
            continue
        paths = lib.paths(j, donors)
        mirror = e.price * np.exp(-np.cumsum(lib.z[donors] * lib.sigma[j], axis=1))
        upper = e.upper + e.upper_slope * np.arange(1, cfg["path_h1_steps"] + 1)
        lower = e.lower + e.lower_slope * np.arange(1, cfg["path_h1_steps"] + 1)
        real = float(lib.close[j + 1])
        code = int(endpoint_codes([real], e.price, e.upper, e.lower, upper[0], lower[0])[0])
        past_code = endpoint_codes(paths[:, 0], e.price, e.upper, e.lower, upper[0], lower[0])
        mirrored_code = endpoint_codes(mirror[:, 0], e.price, e.upper, e.lower, upper[0], lower[0])
        scale = float(lib.sigma[j] * np.sqrt(np.mean(lib.z[donors, 0] ** 2)))
        abs_ret = abs(lib.returns[j + 1])
        fixed_magnitude = e.price * np.exp(np.array([-abs_ret, abs_ret]))
        sign_code = endpoint_codes(fixed_magnitude, e.price, e.upper, e.lower, upper[0], lower[0])
        row = {"event_id": e.event_id, "decision_time": e.decision_time, "h1_bar": j,
               "upper_id": e.upper_id, "lower_id": e.lower_id, "kind": e.kind,
               "width_atr": e.width_atr, "crowded": e.crowded, "year": e.year, "block": e.block,
               "donors": len(donors), "max_donor_end": lib.times[int(donors.max()) + cfg["path_h1_steps"]],
               "sigma_now": lib.sigma[j], "actual_code": code, "actual_inside": float(code == 0),
               "past_blocks_inside": float((past_code == 0).mean()),
               "symmetric_blocks_inside": float(((past_code == 0).mean() + (mirrored_code == 0).mean()) / 2),
               "gaussian_inside": gaussian_inside(e.price, lower[0], upper[0], scale),
               "actual_amplitude_random_sign_inside": float((sign_code == 0).mean()),
               "actual_abs_return": abs_ret, "past_expected_abs_return": float(np.mean(np.abs(lib.z[donors, 0] * lib.sigma[j]))),
               "actual_squared_return": lib.returns[j + 1] ** 2,
               "past_expected_squared_return": float(np.mean((lib.z[donors, 0] * lib.sigma[j]) ** 2)),
               "actual_abs_pips": abs(real - e.price) / .0001,
               "past_expected_abs_pips": float(np.mean(np.abs(paths[:, 0] - e.price)) / .0001),
               "four_available": bool(j < len(lib.valid_start) and lib.valid_start[j])}
        for n, name in enumerate(CLASS_NAMES):
            row[f"past_code_{name}"] = float((past_code == n).mean())
            row[f"symmetric_code_{name}"] = float(((past_code == n).mean() + (mirrored_code == n).mean()) / 2)
        if row["four_available"]:
            actual_path = lib.close[j + 1:j + cfg["path_h1_steps"] + 1][None, :]
            for prefix, sample in [("actual", actual_path), ("past", paths), ("symmetric", np.concatenate([paths, mirror]))]:
                survive, endpoint = path_retention(sample, upper, lower)
                row[f"{prefix}_four_survive"] = float(survive.mean())
                row[f"{prefix}_four_endpoint"] = float(endpoint.mean())
        rows.append(row)
    return pd.DataFrame(rows), exclusions


def paired_interval(d, actual, expected, cfg, block_days=None):
    if len(d) == 0:
        return {"n": 0, "actual": None, "expected": None, "difference": None, "ci95": [None, None]}
    blocks = d.block if block_days is None else ((d.decision_time - pd.Timestamp("2015-01-01", tz="UTC")).dt.total_seconds() // (86400 * block_days)).astype(int)
    delta = d[actual].to_numpy(float) - d[expected].to_numpy(float)
    sums = pd.DataFrame({"block": np.asarray(blocks), "delta": delta}).groupby("block").delta.agg(["sum", "count"])
    rng = np.random.default_rng(cfg["seed"])
    ix = rng.integers(0, len(sums), (cfg["bootstrap_replicates"], len(sums)))
    draws = sums["sum"].to_numpy()[ix].sum(axis=1) / sums["count"].to_numpy()[ix].sum(axis=1)
    return {"n": len(d), "actual": float(d[actual].mean()), "expected": float(d[expected].mean()),
            "difference": float(delta.mean()), "ci95": np.quantile(draws, [.025, .975]).tolist(), "blocks": len(sums)}


def summarize(d, cfg):
    first = d.drop_duplicates(["upper_id", "lower_id"])
    result = {"overall": {}, "first_per_pond": {}, "annual_primary": [], "by_kind_primary": {},
              "donor_counts": {"min": int(d.donors.min()), "median": float(d.donors.median()), "max": int(d.donors.max()), "enumerated_paths": int(d.donors.sum())}}
    for name in NULLS:
        result["overall"][name] = paired_interval(d, "actual_inside", f"{name}_inside", cfg)
        result["first_per_pond"][name] = paired_interval(first, "actual_inside", f"{name}_inside", cfg)
    result["primary_84day_blocks_sensitivity"] = paired_interval(d, "actual_inside", "past_blocks_inside", cfg, 84)
    for year, group in d.groupby("year"):
        result["annual_primary"].append({"year": int(year), **paired_interval(group, "actual_inside", "past_blocks_inside", cfg)})
    for kind, group in d.groupby("kind"):
        result["by_kind_primary"][kind] = paired_interval(group, "actual_inside", "past_blocks_inside", cfg)
    result["classes"] = {name: {"actual": float((d.actual_code == i).mean()), "past_blocks": float(d[f"past_code_{name}"].mean()), "symmetric": float(d[f"symmetric_code_{name}"].mean())} for i, name in enumerate(CLASS_NAMES)}
    four = d[d.four_available]
    result["four_hours"] = {}
    for name in ["past", "symmetric"]:
        result["four_hours"][name] = {measure: paired_interval(four, f"actual_four_{measure}", f"{name}_four_{measure}", cfg) for measure in ["survive", "endpoint"]}
    result["amplitude_check"] = {"actual_mean_abs_pips": float(d.actual_abs_pips.mean()), "past_expected_mean_abs_pips": float(d.past_expected_abs_pips.mean()),
                                  "actual_mean_abs_log_return": float(d.actual_abs_return.mean()), "past_expected_mean_abs_log_return": float(d.past_expected_abs_return.mean()),
                                  "actual_rms_log_return": float(np.sqrt(d.actual_squared_return.mean())), "past_expected_rms_log_return": float(np.sqrt(d.past_expected_squared_return.mean()))}
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default=pd.Timestamp.now(tz="UTC").strftime("round4_%Y%m%dT%H%M%SZ"))
    args = parser.parse_args()
    cfg = json.loads((HERE / "round4.json").read_text())
    source = ROOT / cfg["input_run"]
    out = ROOT / "artifacts" / "eurusd_pond" / args.run_id
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "config.json", cfg)
    files = [HERE / n for n in ["round4.py", "round4.json", "ROUND4_SETUP.md", "test_round4.py", "backtest.py"]]
    (out / "source_snapshot").mkdir()
    for file in files:
        (out / "source_snapshot" / file.name).write_bytes(file.read_bytes())
    events = pd.read_csv(source / "events.csv.gz", parse_dates=["decision_time", "label_end"], float_precision="round_trip")
    h1 = pd.read_csv(source / "h1.csv.gz", parse_dates=["decision_time"], float_precision="round_trip")
    d, exclusions = build_comparisons(events, h1, cfg)
    d.to_csv(out / "comparisons.csv.gz", index=False)
    dump(out / "data_audit.json", exclusions)
    result = summarize(d, cfg)
    dump(out / "results.json", result)
    dump(out / "manifest.json", {"input_run": cfg["input_run"], "input_hashes": {n: digest(source / n) for n in ["events.csv.gz", "h1.csv.gz", "config.json", "manifest.json"]},
         "code_hashes": {p.name: digest(p) for p in files}, "created_utc": str(pd.Timestamp.now(tz="UTC")), "numpy": np.__version__, "pandas": pd.__version__})
    print(json.dumps({"audit": exclusions, "overall": result["overall"], "first_per_pond": result["first_per_pond"], "four_hours": result["four_hours"], "amplitude": result["amplitude_check"]}, indent=2), flush=True)
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
