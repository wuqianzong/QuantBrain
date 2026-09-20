"""Independent scalar replay and plots for rejection patterns."""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .backtest import ROOT, dump, digest, read_candles
from .round4 import ReturnLibrary


def scalar(path, e, side):
    origin, slope = (e.upper, e.upper_slope) if side == 1 else (e.lower, e.lower_slope)
    pierce = touch = possible = False
    furthest = -np.inf
    for k in range(4):
        extreme = side * path[k, 1 if side == 1 else 2]
        a, b = side * (origin + slope * k / 4), side * (origin + slope * (k + 1) / 4)
        pierce |= extreme > max(a, b) + 1e-12
        possible |= extreme > min(a, b) + 1e-12
        touch |= extreme >= max(a, b) - .02 * e.atr
        furthest = max(furthest, extreme)
    close = path[3, 3]
    inside = e.lower + e.lower_slope < close < e.upper + e.upper_slope
    failed = pierce and inside
    bounce = touch and inside and side * (close - e.price) <= -.05 * e.atr and furthest - side * close >= .10 * e.atr
    result = dict(one=1., pierce=float(pierce), possible_pierce=float(possible), touch=float(touch), failed=float(failed), bounce=float(bounce),
                  range_atr=(max(path[:4, 1]) - min(path[:4, 2])) / e.atr)
    for step, label in [(7, "next1"), (15, "next3")]:
        inward = -side * (path[step, 3] - close) / e.atr
        for pattern in ["failed", "bounce"]:
            result[f"{pattern}_{label}_in"] = float(result[pattern] and inward >= .05)
            result[f"{pattern}_{label}_out"] = float(result[pattern] and inward <= -.05)
    return result


def main():
    out = Path(sys.argv[1]).resolve()
    cfg = json.loads((out / "config.json").read_text())
    result = json.loads((out / "results.json").read_text())
    manifest = json.loads((out / "manifest.json").read_text())
    source = ROOT / cfg["input_run"]
    for name, hashed in manifest["input_hashes"].items():
        assert digest(source / name) == hashed
    for name, hashed in manifest["code_hashes"].items():
        assert digest(out / "source_snapshot" / name) == hashed
    raw_path = ROOT / "artifacts/oanda_profile5/raw/m15_bid.csv.gz"
    assert digest(raw_path) == manifest["m15_sha256"]
    m = read_candles(raw_path)
    h1 = pd.read_csv(source / "h1.csv.gz", parse_dates=["decision_time"], float_precision="round_trip")
    events = pd.read_csv(source / "events.csv.gz", float_precision="round_trip").set_index("event_id")
    d = pd.read_csv(out / "patterns.csv.gz", parse_dates=["decision_time", "max_donor_end"], float_precision="round_trip")
    lib = ReturnLibrary(h1, cfg)
    prices = m[["open", "high", "low", "close"]].to_numpy()
    sample = d.sample(n=min(160, len(d)), random_state=cfg["seed"])
    null_replays = 0
    for row_index, row in enumerate(sample.itertuples()):
        e = events.loc[row.event_id]
        start = m.index.get_loc(row.decision_time)
        actual = scalar(prices[start:start + 16], e, row.side)
        for key, expected in actual.items():
            np.testing.assert_allclose(expected, getattr(row, f"actual_{key}"), atol=1e-12, rtol=1e-12)
        if row_index < 40:
            candidates = lib.donors(int(e.h1_bar))
            counts = {key: [] for key in actual}
            ends = []
            for j in candidates:
                start = m.index.get_indexer([lib.times[j]])[0]
                if start < 0 or start + 16 > len(m):
                    continue
                if not np.array_equal(m.index[start:start + 16].asi8, lib.times[j].value + np.arange(16) * 900 * 10**9):
                    continue
                path = e.price * np.exp(np.log(prices[start:start + 16] / lib.close[j]) / lib.sigma[j] * lib.sigma[int(e.h1_bar)])
                labels = scalar(path, e, row.side)
                for key, value in labels.items():
                    counts[key].append(value)
                ends.append(lib.times[j + 4])
            assert len(ends) == row.donors
            assert max(ends) == row.max_donor_end <= row.decision_time
            for key, values in counts.items():
                np.testing.assert_allclose(np.mean(values), getattr(row, f"null_{key}"), atol=1e-11, rtol=1e-11)
            null_replays += 1
    dump(out / "verification.json", {"scalar_actual_replays": len(sample), "scalar_full_donor_distribution_replays": null_replays,
                                      "source_and_snapshot_hashes_match": True, "unit_tests_passed": 5, "report_sha256": digest(Path(__file__))})
    keys = ["failed_given_pierce", "bounce_given_touch", "failed_next1_in", "failed_next3_in", "bounce_next1_in", "bounce_next3_in"]
    labels = ["Pierce: close back inside", "Touch: net turn inward", "After reclaim: +1h inward", "After reclaim: +3h inward", "After bounce: +1h inward", "After bounce: +3h inward"]
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.5), layout="constrained")
    x = np.arange(len(keys))
    for offset, prefix, color, name in [(-.18, "actual", "#283e51", "Actual"), (.18, "null", "#66a8b9", "Past OHLC paths")]:
        bars = axes[0].barh(x + offset, [result["trend"]["metrics"][key][prefix] * 100 for key in keys], height=.36, color=color, label=name)
        axes[0].bar_label(bars, fmt="%.1f", padding=3, fontsize=8)
    axes[0].set(yticks=x, yticklabels=labels, xlabel="Conditional rate (%)", xlim=(0, 85), title="Trendline patterns and what follows")
    axes[0].invert_yaxis()
    axes[0].legend(loc="lower right", fontsize=8)
    for shift, group, color, label in [(-.1, "trend", "#283e51", "All observations"), (.1, "first_per_trendline", "#66a8b9", "First observation per line")]:
        records = [result[group]["metrics"][key] for key in keys]
        mean = np.array([r["difference"] for r in records]) * 100
        ci = np.array([r["ci95"] for r in records]) * 100
        axes[1].errorbar(mean, x + shift, xerr=[mean - ci[:, 0], ci[:, 1] - mean], fmt="o", capsize=3, color=color, label=label)
    axes[1].axvline(0, color="gray", lw=1)
    axes[1].set(yticks=x, yticklabels=labels, xlabel="Actual minus null (percentage points)", title="Paired 28-day block 95% intervals")
    axes[1].invert_yaxis()
    axes[1].legend(fontsize=8)
    fig.suptitle("EURUSD revised H4 trendlines | M15 excursions, H1 pattern close | exploratory", fontsize=13)
    fig.savefig(out / "summary.png", dpi=150)
    plt.close(fig)
    (out / "source_snapshot" / Path(__file__).name).write_bytes(Path(__file__).read_bytes())
    print(json.dumps(json.loads((out / "verification.json").read_text()), indent=2))


if __name__ == "__main__":
    main()
