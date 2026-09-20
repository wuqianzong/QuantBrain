"""Post-run structural illustrations selected chronologically, not by outcomes."""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import numpy as np

from .backtest import ROOT, dump, read_candles, digest
from .round3 import value
from .report_round3 import candles


def main():
    out = Path(sys.argv[1]).resolve()
    cfg = json.loads((out / "config.json").read_text())
    h = read_candles(ROOT / cfg["source"] / "h4_bid.csv.gz")
    h["decision_time"] = h.index + pd.Timedelta(hours=4)
    lines = pd.read_csv(out / "lines.csv.gz", float_precision="round_trip")
    triangles = pd.read_csv(out / "triangles.csv.gz", parse_dates=["decision_time"])
    tri = triangles[triangles.price_inside & (triangles.decision_time >= pd.Timestamp("2024-01-01", tz="UTC"))].iloc[0]
    skipped = lines[(lines.skipped_inside_bars > 0) & (pd.to_datetime(lines.born_time) >= pd.Timestamp("2024-01-01", tz="UTC"))].iloc[0]
    panels = [(int(skipped.born_bar), [skipped.to_dict()], "First new line with skipped inside bars since 2024-01-01"),
              (int(tri.h4_bar), [lines.set_index("id", drop=False).loc[key].to_dict() for key in [tri.upper_id, tri.lower_id]], "First price-inside triangle since 2024-01-01")]
    fig, axes = plt.subplots(2, 1, figsize=(13, 10), layout="constrained")
    for ax, (k, selected, title) in zip(axes, panels):
        start = max(0, min(int(x["pivot_bar"]) for x in selected) - 2)
        end = min(len(h), k + 4)
        candles(ax, h.iloc[start:end], 4)
        for line in selected:
            a, b = int(line["pivot_bar"]), int(line["born_bar"])
            color = "#ce4740" if line["side"] == 1 else "#267baa"
            times = h.decision_time.iloc[a:end]
            ax.plot(times, [value(line, t) for t in times], color=color, lw=1.8,
                    label=f"{'Down' if line['side'] == 1 else 'Up'} line; skipped {int(line['skipped_inside_bars'])} bars")
            for label, index, price in [("A", a, line["pivot_price"]), ("B", b, line["anchor_price"])]:
                ax.scatter([h.decision_time.iloc[index]], [price], color=color, zorder=5)
                ax.annotate(label, (h.decision_time.iloc[index], price), xytext=(4, 8 if line["side"] == 1 else -14), textcoords="offset points", color=color)
            for j in range(a + 1, b):
                ax.axvspan(h.decision_time.iloc[j] - pd.Timedelta(hours=1.7), h.decision_time.iloc[j] + pd.Timedelta(hours=1.7), color=color, alpha=.08)
        ax.axvline(h.decision_time.iloc[k], color="gray", ls="--", label="Observation (extensions held fixed)")
        ax.set_title(f"{title}\n{h.decision_time.iloc[k]}")
        ax.set_ylabel("EURUSD bid")
        ax.ticklabel_format(useOffset=False, style="plain", axis="y")
        ax.legend(fontsize=9)
    fig.savefig(out / "revised_anchors.png", dpi=150)
    plt.close(fig)
    d = pd.read_csv(out / "comparisons.csv.gz", parse_dates=["decision_time", "max_donor_end"], float_precision="round_trip")
    events = pd.read_csv(out / "events.csv.gz", float_precision="round_trip").set_index("event_id")
    h1 = pd.read_csv(out / "h1.csv.gz", float_precision="round_trip")
    e = events.loc[d.event_id]
    actual = h1.close.to_numpy()[d.h1_bar.to_numpy(int) + 1]
    expected = ((actual > (e.lower + e.lower_slope).to_numpy()) & (actual < (e.upper + e.upper_slope).to_numpy())).astype(float)
    np.testing.assert_array_equal(expected, d.actual_inside)
    assert (d.max_donor_end <= d.decision_time).all()
    manifest = json.loads((out / "manifest.json").read_text())
    for name, hashed in manifest["code_hashes"].items():
        assert digest(out / "source_snapshot" / name) == hashed
    verification = json.loads((out / "verification.json").read_text())
    verification.update({"all_actual_next_H1_indicators_verified": len(d), "all_random_donor_end_times_causal": True,
                         "snapshot_hashes_verified": True, "compatibility_tests": 7})
    dump(out / "verification.json", verification)
    dump(out / "structural_preview.json", {"selection": "post-run earliest qualifying structural examples since 2024-01-01; no future outcome filter",
                                          "skip_example_B": int(skipped.born_bar), "triangle_example_H4": int(tri.h4_bar),
                                          "script_sha256": digest(Path(__file__))})
    (out / "source_snapshot" / Path(__file__).name).write_bytes(Path(__file__).read_bytes())
    print(verification)


if __name__ == "__main__":
    main()
