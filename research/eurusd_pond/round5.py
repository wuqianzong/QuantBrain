"""Run revised effective-candle boundaries with existing paired path controls."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .backtest import HERE, ROOT, dump, digest, load_data
from .effective_trendlines import structures, triangle
from .round3 import build, value
from .round4 import build_comparisons, summarize
from .report_round3 import candles


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    out = ROOT / "artifacts/eurusd_pond" / args.run_id
    out.mkdir(parents=True, exist_ok=False)
    cfg = json.loads((HERE / "round3.json").read_text())
    cfg["version"] = "round5-effective-wick-anchors-2026-09-20"
    random_cfg = json.loads((HERE / "round4.json").read_text())
    random_cfg["input_run"] = str(out.relative_to(ROOT))
    dump(out / "config.json", cfg)
    dump(out / "random_config.json", random_cfg)
    sources = [HERE / name for name in ["round5.py", "effective_trendlines.py", "test_effective_trendlines.py", "ROUND5_SETUP.md", "round3.py", "round3.json", "round4.py", "round4.json", "backtest.py", "report_round3.py"]]
    (out / "source_snapshot").mkdir()
    for source in sources:
        (out / "source_snapshot" / source.name).write_bytes(source.read_bytes())
    h, m, audit = load_data(ROOT / cfg["source"])
    events, h1, lines, coverage = build(h, m, cfg, structure_builder=structures)
    events.to_csv(out / "events.csv.gz", index=False)
    h1.to_csv(out / "h1.csv.gz")
    lines.to_csv(out / "lines.csv.gz", index=False)
    # Independently verify each stored line's endpoints and every skipped candle.
    for line in lines.itertuples():
        a, b = h.iloc[line.pivot_bar], h.iloc[line.born_bar]
        between = h.iloc[line.pivot_bar + 1:line.born_bar]
        assert ((between.high < a.high) & (between.low > a.low)).all()
        assert not (b.high < a.high and b.low > a.low)
        assert line.pivot_price == (a.high if line.side == 1 else a.low)
        assert line.anchor_price == (b.high if line.side == 1 else b.low)
        assert line.side * line.slope < 0
        delta_hours = (b.decision_time - a.decision_time).total_seconds() / 3600
        np.testing.assert_allclose(line.slope, (line.anchor_price - line.pivot_price) / delta_hours, atol=1e-14)
    comparisons, random_audit = build_comparisons(events, h1, random_cfg)
    comparisons.to_csv(out / "comparisons.csv.gz", index=False)
    results = summarize(comparisons, random_cfg)
    dump(out / "results.json", results)
    snapshots, _ = structures(h, cfg)
    triangles = []
    for i, snapshot in enumerate(snapshots):
        if not h.full.iloc[i] or not cfg["first_evaluation_year"] <= h.decision_time.iloc[i].year <= cfg["last_evaluation_year"]:
            continue
        info = triangle(snapshot, h.decision_time.iloc[i], h.close.iloc[i])
        if info:
            triangles.append({"h4_bar": i, "decision_time": h.decision_time.iloc[i], **info})
    tri = pd.DataFrame(triangles)
    tri.to_csv(out / "triangles.csv.gz", index=False)
    examples = []
    for date in random_cfg["example_dates"]:
        pool = tri[(tri.decision_time.dt.strftime("%Y-%m-%d") == date) & tri.price_inside]
        if pool.empty:
            examples.append({"date": date, "status": "no qualifying triangle"})
            continue
        e = pool.iloc[0]
        k = int(e.h4_bar)
        selected = [x for side in [1, -1] for x in snapshots[k][side] if x["kind"] == "trend"]
        start = max(0, min(x["pivot_bar"] for x in selected) - 2)
        end = min(len(h), k + 7)
        fig, ax = plt.subplots(figsize=(12, 5), layout="constrained")
        candles(ax, h.iloc[start:end], 4)
        times = pd.DatetimeIndex(h.decision_time.iloc[start:end])
        for line in selected:
            color = "#cf433d" if line["side"] == 1 else "#267baa"
            segment = times[times >= h.decision_time.iloc[line["pivot_bar"]]]
            ax.plot(segment, [value(line, t) for t in segment], color=color, linewidth=1.7,
                    label=f"{'Down' if line['side'] == 1 else 'Up'}: {line['skipped_inside_bars']} inside bars skipped")
            for label, index, price in [("A", line["pivot_bar"], line["pivot_price"]), ("B", line["born_bar"], line["anchor_price"])]:
                ax.scatter([h.decision_time.iloc[index]], [price], color=color, zorder=5)
                ax.annotate(label, (h.decision_time.iloc[index], price), xytext=(3, 7 if line["side"] == 1 else -14), textcoords="offset points", color=color)
        event_pool = events[events.decision_time == e.decision_time]
        if len(event_pool):
            event = event_pool.iloc[0]
            for ident, price in [(event.upper_id, event.upper), (event.lower_id, event.lower)]:
                if ident.startswith("H"):
                    ax.axhline(price, color="#bd9338", ls=":", label="Nearest horizontal pond boundary")
        ax.axvline(e.decision_time, color="gray", ls="--", label="Observation; future is to the right")
        ax.set_title(f"Revised wick anchors | {e.decision_time}\nBoth trendlines kept; extensions fixed at observation (not future live replacements)")
        ax.set_ylabel("EURUSD bid")
        ax.ticklabel_format(useOffset=False, style="plain", axis="y")
        ax.legend(fontsize=8)
        fig.savefig(out / f"triangle_{date}.png", dpi=150)
        plt.close(fig)
        examples.append({"date": date, "h4_bar": k, "decision_time": str(e.decision_time)})
    dump(out / "examples.json", examples)
    dump(out / "data_audit.json", {"source": audit, "candidate_coverage": coverage, "random": random_audit,
                                   "lines": len(lines), "lines_with_skipped_candles": int((lines.skipped_inside_bars > 0).sum()),
                                   "dual_line_h4_observations": len(tri), "positive_triangle_h4": int(tri.has_space.sum()),
                                   "price_inside_triangle_h4": int(tri.price_inside.sum())})
    dump(out / "verification.json", {"all_line_anchors_and_skipped_bars_verified": len(lines), "unit_tests": 7})
    dump(out / "manifest.json", {"source_hashes": audit["source_hashes"], "code_hashes": {p.name: digest(p) for p in sources}, "created_utc": str(pd.Timestamp.now(tz="UTC"))})
    print(json.dumps({"overall": results["overall"]["past_blocks"], "first_per_pond": results["first_per_pond"]["past_blocks"], "examples": examples, "lines": len(lines)}, indent=2))


if __name__ == "__main__":
    main()
