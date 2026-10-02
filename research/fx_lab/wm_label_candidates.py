"""Sample W/M candidates for human labelling (2015-2026 data only).

The detector is deliberately looser than wm_shape_study (1.0 ATR pivots,
0.75 ATR tolerance, wider separation) so the sample contains both clean and
ugly patterns. Each candidate is cut at its neckline-break bar, so the
labeller judges the shape at decision time without seeing the outcome.
Pair and date are withheld from the page and kept in ``meta.csv`` for the
later fit. The 2005-2014 holdout is not touched.

Run: python -m research.fx_lab.wm_label_candidates --out <dir>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.data import MAJORS, bars
from research.fx_lab.wm_shape_study import TF_SPEC, confirmed_pivots, pattern_signals

ROOT = Path(__file__).resolve().parents[2]
META_OUT = ROOT / "artifacts" / "fx_lab" / "wm_labels"
LOOSE = {"H4": {"min_sep": 3, "max_sep": 40}, "H1": {"min_sep": 6, "max_sep": 80}}
SAMPLE = {"H4": 160, "H1": 80}
CONTEXT_BARS = 60
SEED = 20261001


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="directory for the page's candidates.json")
    args = parser.parse_args()
    rng = np.random.default_rng(SEED)
    items, meta = [], []
    for tf, n in SAMPLE.items():
        pool = []
        for pair in MAJORS:
            df = bars(pair, tf)
            pivots = confirmed_pivots(df, 1.0)
            signals = pattern_signals(df, pivots, tolerance=0.75, confirm_wait=TF_SPEC[tf]["confirm_wait"], **LOOSE[tf])
            pool += [(pair, df, s) for s in signals if s.first_pivot_i >= CONTEXT_BARS]
        # Balance W and M, then sample without replacement.
        chosen = []
        for side in (1, -1):
            side_pool = [item for item in pool if item[2].side == side]
            picks = rng.choice(len(side_pool), size=n // 2, replace=False)
            chosen += [side_pool[i] for i in picks]
        for pair, df, s in chosen:
            start, end = s.first_pivot_i - CONTEXT_BARS, s.signal_i + 1
            window = df.iloc[start:end]
            digits = 3 if pair.endswith("JPY") else 5
            cid = f"{tf}-{len(items):03d}"
            items.append({
                "id": cid, "tf": tf, "kind": "W" if s.side > 0 else "M",
                "o": window.mid_o.round(digits).tolist(), "h": window.mid_h.round(digits).tolist(),
                "l": window.mid_l.round(digits).tolist(), "c": window.mid_c.round(digits).tolist(),
                "p1": s.first_pivot_i - start, "p2": s.second_pivot_i - start,
                "neck": round(float(s.neckline), digits), "sig": s.signal_i - start,
            })
            meta.append({"id": cid, "tf": tf, "pair": pair, "kind": "W" if s.side > 0 else "M",
                         "signal_time": df.index[s.signal_i], "first_pivot_time": df.index[s.first_pivot_i],
                         "second_pivot_time": df.index[s.second_pivot_i], "signal_i": s.signal_i,
                         "first_pivot_i": s.first_pivot_i, "second_pivot_i": s.second_pivot_i,
                         "neckline": s.neckline, "extreme": s.extreme, "atr": s.atr})
        print(f"{tf}: pool {len(pool)}, sampled {len(chosen)}", flush=True)
    order = rng.permutation(len(items))
    items = [items[i] for i in order]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "candidates.json").write_text(json.dumps(items, separators=(",", ":")), encoding="utf-8")
    META_OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(meta).to_csv(META_OUT / "meta.csv", index=False)
    print(f"{len(items)} candidates, {(out / 'candidates.json').stat().st_size / 1e6:.2f} MB", flush=True)


if __name__ == "__main__":
    main()
