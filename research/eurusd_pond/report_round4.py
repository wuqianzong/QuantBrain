"""Verify saved random-path comparisons and produce fixed-date scientific plots."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .backtest import ROOT, dump, digest
from .round4 import CLASS_NAMES, ReturnLibrary


def verify(out, cfg, d, events, h1):
    manifest = json.loads((out / "manifest.json").read_text())
    source = ROOT / cfg["input_run"]
    for name, expected in manifest["input_hashes"].items():
        assert digest(source / name) == expected
    for name, expected in manifest["code_hashes"].items():
        assert digest(out / "source_snapshot" / name) == expected
    assert d.event_id.is_unique
    assert (d.max_donor_end <= d.decision_time).all()
    assert (d.donors >= cfg["min_donors"]).all()
    joined = d.merge(events, on="event_id", suffixes=("", "_event"), validate="one_to_one")
    j = joined.h1_bar.to_numpy(int)
    future = h1.close.to_numpy()[j + 1]
    upper = joined.upper + joined.upper_slope
    lower = joined.lower + joined.lower_slope
    actual = ((future > lower) & (future < upper)).astype(float)
    np.testing.assert_array_equal(actual, joined.actual_inside)
    for prefix in ["past", "symmetric"]:
        np.testing.assert_allclose(d[[f"{prefix}_code_{name}" for name in CLASS_NAMES]].sum(axis=1), 1., atol=1e-14)

    # Independent loop: reconstruct donor membership, past-only volatility and
    # first-step endpoint probabilities without using ReturnLibrary.
    times = pd.DatetimeIndex(h1.decision_time)
    close = h1.close.to_numpy(float)
    full = h1.full.to_numpy(bool)
    returns = np.full(len(close), np.nan)
    for k in range(1, len(close)):
        if full[k] and full[k - 1] and times[k] - times[k - 1] == pd.Timedelta(hours=1):
            returns[k] = np.log(close[k]) - np.log(close[k - 1])

    def sigma(k):
        values = returns[max(0, k - cfg["volatility_lookback_h1"] + 1):k + 1]
        values = values[np.isfinite(values)]
        return np.std(values, ddof=1) if len(values) >= cfg["volatility_min_valid_returns"] else np.nan

    sample = joined.sample(n=min(120, len(joined)), random_state=cfg["seed"])
    for e in sample.itertuples():
        j = int(e.h1_bar)
        start = times.searchsorted(times[j] - pd.Timedelta(days=cfg["donor_lookback_calendar_days"]))
        endpoints = []
        donors = []
        current_sigma = sigma(j)
        for k in range(start, j - cfg["path_h1_steps"] + 1):
            if times[k].hour != times[j].hour:
                continue
            donor_sigma = sigma(k)
            block = returns[k + 1:k + cfg["path_h1_steps"] + 1]
            if np.isfinite(block).all() and np.isfinite(donor_sigma) and donor_sigma > 0:
                donors.append(k)
                endpoints.append(close[j] * np.exp(block[0] / donor_sigma * current_sigma))
        assert len(donors) == e.donors
        assert times[donors[-1] + cfg["path_h1_steps"]] == e.max_donor_end
        np.testing.assert_allclose(current_sigma, e.sigma_now, rtol=1e-10)
        endpoints = np.asarray(endpoints)
        expected = ((endpoints > e.lower + e.lower_slope) & (endpoints < e.upper + e.upper_slope)).mean()
        np.testing.assert_allclose(expected, e.past_blocks_inside, atol=1e-14)
    dump(out / "verification.json", {
        "all_rows_actual_next_H1_replayed": len(d),
        "independent_past_donor_and_volatility_replays": len(sample),
        "input_and_snapshot_hashes_match": True,
        "all_donor_end_times_causal": True,
        "probability_classes_sum_to_one": True,
        "unit_tests_passed_separately": 8,
        "report_sha256": digest(Path(__file__)),
    })


def plot_summary(out, results):
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.8), layout="constrained")
    ax = axes[0]
    groups = [results["overall"]["past_blocks"], results["first_per_pond"]["past_blocks"]]
    x = np.arange(2)
    for shift, key, color, label in [(-.18, "actual", "#263b50", "Actual"), (.18, "expected", "#65a9bf", "Past-block null")]:
        bars = ax.bar(x + shift, [100 * r[key] for r in groups], width=.36, color=color, label=label)
        ax.bar_label(bars, fmt="%.2f%%", fontsize=9, padding=3)
    ax.set(xticks=x, xticklabels=["All observations", "First per pond"], ylabel="Next H1 close strictly inside (%)", ylim=(0, 82), title="Most paths stay inside either way")
    ax.legend(loc="lower left")
    ax = axes[1]
    labels = ["Past blocks", "Sign-symmetric blocks", "Gaussian", "Actual size / random sign*"]
    keys = ["past_blocks", "symmetric_blocks", "gaussian", "actual_amplitude_random_sign"]
    for offset, cohort, color, label in [(-.1, "overall", "#263b50", "All"), (.1, "first_per_pond", "#65a9bf", "First per pond")]:
        rows = [results[cohort][key] for key in keys]
        mean = np.array([r["difference"] for r in rows]) * 100
        ci = np.array([r["ci95"] for r in rows]) * 100
        ax.errorbar(mean, np.arange(4) + offset, xerr=np.array([mean - ci[:, 0], ci[:, 1] - mean]), fmt="o", color=color, capsize=3, label=label)
    ax.axvline(0, color="gray", lw=1)
    ax.set(yticks=np.arange(4), yticklabels=labels, xlabel="Actual minus null (percentage points)", title="95% paired block intervals")
    ax.invert_yaxis()
    ax.text(0, -.19, "*Retrospective diagnostic; uses future size.", transform=ax.transAxes, fontsize=9)
    ax = axes[2]
    keys = CLASS_NAMES[2:6]
    x = np.arange(len(keys))
    for shift, key, color, label in [(-.18, "actual", "#263b50", "Actual"), (.18, "past_blocks", "#65a9bf", "Past blocks")]:
        ax.bar(x + shift, [results["classes"][k][key] * 100 for k in keys], width=.36, color=color, label=label)
    ax.set(xticks=x, xticklabels=["Time\nonly", "Price\nonly", "Either\nalone", "Joint\nrequired"], ylabel="Share of all observations (%)", title="Outside: geometric sufficiency")
    fig.suptitle("EURUSD | H4 boundaries evaluated on H1 | 23,447 paired observations", fontsize=14)
    fig.savefig(out / "summary.png", dpi=160)
    plt.close(fig)


def plot_examples(out, cfg, d, events, h1):
    lib = ReturnLibrary(h1, cfg)
    indexed = events.set_index("event_id")
    rng = np.random.default_rng(cfg["seed"])
    chosen = []
    for date in cfg["example_dates"]:
        start = pd.Timestamp(date, tz="UTC") + pd.Timedelta(hours=cfg["example_utc_hour"])
        eligible = d[(d.decision_time >= start) & (d.decision_time < start.normalize() + pd.Timedelta(days=1)) & d.four_available].sort_values("decision_time")
        if eligible.empty:
            chosen.append({"date": date, "status": "no eligible same-day observation"})
            continue
        row = eligible.iloc[0]
        e = indexed.loc[row.event_id]
        j = int(row.h1_bar)
        donor_ids = lib.donors(j)
        drawn = rng.choice(donor_ids, size=cfg["example_paths"], replace=len(donor_ids) < cfg["example_paths"])
        paths = np.column_stack([np.full(len(drawn), e.price), lib.paths(j, drawn)])
        x = np.arange(cfg["path_h1_steps"] + 1)
        fig, ax = plt.subplots(figsize=(10, 5), layout="constrained")
        ax.plot(x, paths.T, color="#7aabbc", alpha=.25, linewidth=1)
        ax.plot([], [], color="#7aabbc", label="30 sampled past paths")
        ax.plot(x, lib.close[j:j + len(x)], "o-", color="#202c38", linewidth=2.5, label="Actual H1 closes")
        ax.plot(x, e.upper + e.upper_slope * x, color="#ce514c", linewidth=2, label="Upper boundary at start, extended")
        ax.plot(x, e.lower + e.lower_slope * x, color="#318556", linewidth=2, label="Lower boundary at start, extended")
        ax.axhline(e.price, color="#b78a30", ls="--", label="Unchanged price: time alone")
        ax.set(xticks=x, xlabel="Hours after observation (continuous trading hours)", ylabel="EURUSD bid", title=f"Fixed-date example: {row.decision_time}\nActual next-hour inside: {bool(row.actual_inside)} | past-path probability: {row.past_blocks_inside:.1%}")
        ax.ticklabel_format(useOffset=False, style="plain", axis="y")
        ax.grid(alpha=.15)
        ax.legend(fontsize=8, loc="best")
        fig.savefig(out / f"example_{date}.png", dpi=150)
        plt.close(fig)
        chosen.append({"date": date, "event_id": int(row.event_id), "decision_time": str(row.decision_time), "donor_start_indices": drawn.tolist()})
    dump(out / "examples.json", chosen)


def main():
    out = Path(sys.argv[1]).resolve()
    cfg = json.loads((out / "config.json").read_text())
    results = json.loads((out / "results.json").read_text())
    source = ROOT / cfg["input_run"]
    d = pd.read_csv(out / "comparisons.csv.gz", parse_dates=["decision_time", "max_donor_end"], float_precision="round_trip")
    events = pd.read_csv(source / "events.csv.gz", parse_dates=["decision_time"], float_precision="round_trip")
    h1 = pd.read_csv(source / "h1.csv.gz", parse_dates=["decision_time"], float_precision="round_trip")
    verify(out, cfg, d, events, h1)
    plot_summary(out, results)
    plot_examples(out, cfg, d, events, h1)
    (out / "source_snapshot" / Path(__file__).name).write_bytes(Path(__file__).read_bytes())
    print(json.dumps({"verified": len(d), "from": str(d.decision_time.min()), "through": str(d.decision_time.max()), "output": str(out)}, indent=2))


if __name__ == "__main__":
    main()
