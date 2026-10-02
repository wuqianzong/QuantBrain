"""W/M defined by the trader's eye (Rule A), tested once on untouched 2005-2014 data.

Pre-registered before any run (2026-10-01).

Shape. Rule A was fitted to 240 hand-labelled 2015-2026 charts
(research/fx_lab/wm_label_features.py) and confirmed by the user. Candidates
come from the same loose detector the labeller saw: pivots confirmed after a
1.0 ATR reversal, two same-kind pivots within 0.75 ATR, separation 3-40 bars
(H4) or 6-80 (H1), neckline break within the frozen confirmation wait. A
candidate is an "eye" pattern when, measured exactly as in the labelling
features (ATR at the break bar):
  * the lows (highs) are at least 7 bars apart,
  * the second low is within 0.25 ATR of the first,
  * the neckline break comes within 7 bars of the second low.
On the labels, Rule A selected 45 of 240 charts: 44% labelled Clear, 69%
Clear or Weak, against base rates of 18% and 46%.

Data: OANDA M15 bid/ask 2005-2014 for the 7 USD majors, resampled to H1 and
H4. No study has used this period. The 2015-2026 cache is reported as a
cross-check only, because the labels came from it.

Side A, the reversal trade at the neckline break, with exits frozen from
wm_shape_study's design selection: H1 stop pad 0.25 ATR, target 0.75 x height;
H4 stop pad 0.25 ATR, target 1.0 x height; holding caps from TF_SPEC.
Next-bar bid/ask, 0.1 pip slippage, financing, stop-first, one position per
pair. Compared with the loose candidates that fail Rule A (the control). Also
reported: eye patterns at a real level (round number or prior 1/5/20-day
extreme within 0.5 ATR, known before the first pivot).
PASS (per timeframe): on 2005-2014 the eye portfolio has mean net R > 0 with
t > 2, at least 4 of 7 pairs positive, and a mean above the control.

Side B, the failed eye test (stop-cascade breakout): an eye-shaped pair of
pivots (separation >= 7, within 0.25 ATR) where, before any neckline break,
a close goes beyond the pattern extreme within the confirmation wait. Trade in
the break direction at the next bar: stop = extreme -/+ stop_atr x ATR,
target = target_r x risk. Grid stop_atr {0.5, 1.0} x target_r {1.5, 2.5},
selected on 2005-2010 by mean net R. PASS: the selection has mean net R > 0
with t > 2 and at least 4 of 7 pairs positive on 2005-2010, and on 2011-2014
mean net R > 0 with at least 4 of 7 pairs positive.

No rule, threshold or window changes after results are seen.

Run: python -m research.fx_lab.wm_eye_study
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.data import MAJORS, bars
from research.fx_lab.engine import atr
from research.fx_lab.wm_level_study import (
    anchors, day_levels, execute, failed_test_signals, load_holdout, stats,
)
from research.fx_lab.wm_shape_study import TF_SPEC, backtest, confirmed_pivots, pattern_signals

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "fx_lab" / "wm_eye_study_20261001"
LOOSE = {"H4": {"min_sep": 3, "max_sep": 40}, "H1": {"min_sep": 6, "max_sep": 80}}
EXITS = {"H1": {"stop_pad": 0.25, "target_mult": 0.75}, "H4": {"stop_pad": 0.25, "target_mult": 1.0}}
RULE = {"min_sep": 7, "max_gap_atr": 0.25, "max_bars_to_break": 7}
B_STOPS, B_TARGETS = (0.5, 1.0), (1.5, 2.5)
WINDOWS = {"holdout": ("2005-01-01", "2015-01-01"), "h_2005_2010": ("2005-01-01", "2011-01-01"),
           "h_2011_2014": ("2011-01-01", "2015-01-01"), "crosscheck_2015_2026": ("2015-01-01", "2026-09-05")}


def is_eye(df: pd.DataFrame, s, av: np.ndarray) -> bool:
    lo = df.mid_l.to_numpy(float) if s.side > 0 else -df.mid_h.to_numpy(float)
    a = av[s.signal_i]
    gap = (lo[s.second_pivot_i] - lo[s.first_pivot_i]) / a
    return (s.second_pivot_i - s.first_pivot_i >= RULE["min_sep"] and abs(gap) <= RULE["max_gap_atr"]
            and s.signal_i - s.second_pivot_i <= RULE["max_bars_to_break"])


def tag(frame: pd.DataFrame, window_name: str) -> pd.DataFrame:
    frame = frame.copy()
    frame["window"] = window_name
    return frame


def run(tf: str) -> list[pd.DataFrame]:
    spec, exits = TF_SPEC[tf], EXITS[tf]
    out = []
    for pair in MAJORS:
        holdout = load_holdout(pair, tf)
        recent = bars(pair, tf)
        recent = recent[recent.index >= pd.Timestamp("2015-01-01", tz="UTC")]
        for source, df in (("holdout", holdout), ("crosscheck", recent)):
            av = atr(df, 14).bfill().to_numpy(float)
            position, levels = day_levels(df)
            pivots = confirmed_pivots(df, 1.0)
            signals = pattern_signals(df, pivots, tolerance=0.75, confirm_wait=spec["confirm_wait"], **LOOSE[tf])
            eye = [s for s in signals if is_eye(df, s, av)]
            control = [s for s in signals if not is_eye(df, s, av)]
            at_level = [s for s in eye if anchors(s.extreme, s.side, s.first_pivot_i, av[s.first_pivot_i], 0.5, pair, position, levels)]
            for name, chosen in (("A_eye", eye), ("A_control", control), ("A_eye_at_level", at_level)):
                trades = backtest(df, pair, chosen, hold=spec["hold"], **exits)
                trades["variant"], trades["tf"], trades["source"] = name, tf, source
                out.append(trades)
            failed = failed_test_signals(df, pivots, tolerance=RULE["max_gap_atr"], min_sep=RULE["min_sep"],
                                         max_sep=LOOSE[tf]["max_sep"], confirm_wait=spec["confirm_wait"])
            for stop_atr, target_r in itertools.product(B_STOPS, B_TARGETS):
                trades = execute(df, pair, failed, stop_atr=stop_atr, target_r=target_r, hold=spec["hold"])
                trades["variant"], trades["tf"], trades["source"] = f"B_{stop_atr}_{target_r}", tf, source
                out.append(trades)
            print(json.dumps({"tf": tf, "pair": pair, "source": source, "loose": len(signals), "eye": len(eye),
                              "eye_at_level": len(at_level), "failed_tests": len(failed)}), flush=True)
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frames = [f for tf in ("H1", "H4") for f in run(tf) if len(f)]
    ledger = pd.concat(frames, ignore_index=True)
    ledger.to_csv(OUT / "trades.csv.gz", index=False, compression="gzip")
    when = pd.to_datetime(ledger.entry_time, utc=True)
    rows = []
    for (tf, variant), part in ledger.groupby(["tf", "variant"]):
        t = pd.to_datetime(part.entry_time, utc=True)
        for name, (s, e) in WINDOWS.items():
            mask = (t >= pd.Timestamp(s, tz="UTC")) & (t < pd.Timestamp(e, tz="UTC"))
            rows.append({"tf": tf, "variant": variant, "window": name, **stats(part[mask])})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "summary.csv", index=False)
    get = {(r.tf, r.variant, r.window): r for r in table.itertuples()}
    verdict = {}
    for tf in ("H1", "H4"):
        eye, ctrl = get[(tf, "A_eye", "holdout")], get[(tf, "A_control", "holdout")]
        verdict[f"A {tf}"] = {"pass": bool(eye.mean_r > 0 and eye.t > 2 and eye.positive_pairs >= 4 and eye.mean_r > ctrl.mean_r),
                              "eye": eye._asdict(), "control": ctrl._asdict()}
        best = max((f"B_{s}_{t}" for s, t in itertools.product(B_STOPS, B_TARGETS)),
                   key=lambda v: get[(tf, v, "h_2005_2010")].mean_r if (tf, v, "h_2005_2010") in get else -9)
        d, v = get.get((tf, best, "h_2005_2010")), get.get((tf, best, "h_2011_2014"))
        verdict[f"B {tf}"] = {"selected": best,
                              "pass": bool(d is not None and v is not None and d.mean_r > 0 and d.t > 2 and d.positive_pairs >= 4
                                           and v.mean_r > 0 and v.positive_pairs >= 4),
                              "2005_2010": d._asdict() if d is not None else None, "2011_2014": v._asdict() if v is not None else None}
    (OUT / "verdict.json").write_text(json.dumps(verdict, indent=1, default=str), encoding="utf-8")
    view = table.pivot_table(index=["tf", "variant"], columns="window", values=["trades", "mean_r", "t", "positive_pairs"], aggfunc="first")
    view.columns = [f"{v}_{w}" for v, w in view.columns]
    order = [f"{v}_{w}" for w in WINDOWS for v in ("trades", "mean_r", "t", "positive_pairs")]
    with pd.option_context("display.width", 260, "display.max_rows", 100, "display.max_columns", 30):
        print(view[[c for c in order if c in view.columns]].to_string())
    print(json.dumps({k: {"pass": v["pass"], **({"selected": v["selected"]} if "selected" in v else {})} for k, v in verdict.items()}, indent=1))


if __name__ == "__main__":
    main()
