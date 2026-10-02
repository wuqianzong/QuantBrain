"""Shape measurements for the labelled W/M candidates, and the label fit.

Every measurement uses only bars up to the neckline-break bar, the same view
the labeller saw. Prices are expressed in ATR(14) at the break bar, so pairs
and timeframes are comparable. Stated for a W; an M is mirrored.

  height_atr         neckline minus the lower of the two lows
  low_gap_atr        second low minus first low (+ = higher second low, - = undercut)
  separation         bars between the two lows
  symmetry           bars first-low->peak divided by bars peak->second-low (<=1 side / >=1 side, as min/max)
  prior_move_atr     highest high in the 60 bars before the first low, minus that low (the decline into the W)
  prior_to_height    prior_move_atr / height_atr
  prominence_atr     lowest low of the 60 bars before the first low, minus the pattern low (>0 = new low)
  interior_swings    reversals of at least 0.5 ATR between the two lows (messiness)
  peak_share         the neckline peak's rise as a share of the prior decline
  break_atr          break-bar close beyond the neckline
  bars_to_break      bars from the second low to the break
  second_leg_atr     how far the second rally has run by the break (break close minus second low)

Run: python -m research.fx_lab.wm_label_features            (features only)
     python -m research.fx_lab.wm_label_features --fit (after labelling; reads artifacts/fx_lab/wm_labels/labels.json)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.fx_lab.data import bars
from research.fx_lab.engine import atr

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "artifacts" / "fx_lab" / "wm_labels"
CONTEXT = 60


def interior_swings(high: np.ndarray, low: np.ndarray, threshold: float) -> int:
    swings, direction, extreme = 0, 0, (high[0] + low[0]) / 2
    for h, l in zip(high, low):
        if direction >= 0:
            if h > extreme:
                extreme = h
            elif extreme - l >= threshold:
                swings += 1; direction = -1; extreme = l
        else:
            if l < extreme:
                extreme = l
            elif h - extreme >= threshold:
                swings += 1; direction = 1; extreme = h
    return swings


def features() -> pd.DataFrame:
    meta = pd.read_csv(DIR / "meta.csv")
    cache: dict[tuple[str, str], pd.DataFrame] = {}
    rows = []
    for m in meta.itertuples():
        key = (m.pair, m.tf)
        if key not in cache:
            df = bars(m.pair, m.tf)
            df["atr"] = atr(df, 14).bfill()
            cache[key] = df
        df = cache[key]
        sign = 1 if m.kind == "W" else -1
        # Mirror an M into a W: flip prices so "low" logic applies to both.
        hi = df.mid_h.to_numpy(float) if sign > 0 else -df.mid_l.to_numpy(float)
        lo = df.mid_l.to_numpy(float) if sign > 0 else -df.mid_h.to_numpy(float)
        cl = df.mid_c.to_numpy(float) * sign
        a = float(df.atr.iat[m.signal_i])
        p1, p2, s = int(m.first_pivot_i), int(m.second_pivot_i), int(m.signal_i)
        neck = float(m.neckline) * sign
        low1, low2 = lo[p1], lo[p2]
        base = min(low1, low2)
        peak_i = p1 + int(np.argmax(hi[p1 : p2 + 1]))
        before = slice(max(0, p1 - CONTEXT), p1)
        prior_move = float(hi[before].max() - low1)
        height = neck - base
        left, right = max(peak_i - p1, 1), max(p2 - peak_i, 1)
        rows.append({
            "id": m.id, "tf": m.tf, "kind": m.kind, "pair": m.pair,
            "height_atr": height / a,
            "low_gap_atr": (low2 - low1) / a,
            "separation": p2 - p1,
            "symmetry": min(left, right) / max(left, right),
            "prior_move_atr": prior_move / a,
            "prior_to_height": prior_move / height if height > 0 else np.nan,
            "prominence_atr": float(lo[before].min() - base) / a,
            "interior_swings": interior_swings(hi[p1 : p2 + 1], lo[p1 : p2 + 1], 0.5 * a),
            "peak_share": height / prior_move if prior_move > 0 else np.nan,
            "break_atr": (cl[s] - neck) / a,
            "bars_to_break": s - p2,
            "second_leg_atr": (cl[s] - low2) / a,
        })
    out = pd.DataFrame(rows)
    out.to_csv(DIR / "features.csv", index=False)
    return out


def fit(feature_frame: pd.DataFrame, labels_path: Path) -> None:
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import cross_val_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.tree import DecisionTreeClassifier, export_text

    labels = pd.DataFrame(json.loads(labels_path.read_text()))
    data = feature_frame.merge(labels[["id", "label"]], on="id")
    columns = [c for c in feature_frame.columns if c not in {"id", "tf", "kind", "pair"}]
    data["tf_h4"] = (data.tf == "H4").astype(int)
    columns.append("tf_h4")
    print(data.label.value_counts().to_string())
    print(data.groupby("label")[columns].median().T.round(2).to_string())
    clear_vs_not = data[data.label.isin(["clear", "no"])].copy()
    y = (clear_vs_not.label == "clear").astype(int)
    X = clear_vs_not[columns].fillna(clear_vs_not[columns].median())
    for depth in (2, 3):
        tree = DecisionTreeClassifier(max_depth=depth, min_samples_leaf=8, class_weight="balanced", random_state=0)
        print(f"tree depth {depth}: 5-fold balanced accuracy {cross_val_score(tree, X, y, cv=5, scoring='balanced_accuracy').mean():.3f}")
        print(export_text(tree.fit(X, y), feature_names=columns))
    logit = make_pipeline(StandardScaler(), LogisticRegression(C=0.5, class_weight="balanced", max_iter=1000))
    print(f"logistic: 5-fold balanced accuracy {cross_val_score(logit, X, y, cv=5, scoring='balanced_accuracy').mean():.3f}")
    coefs = pd.Series(logit.fit(X, y)[-1].coef_[0], index=columns).sort_values()
    print(coefs.round(2).to_string())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fit", action="store_true")
    args = parser.parse_args()
    frame = features()
    print(frame.describe().T.round(2).to_string())
    if args.fit:
        fit(frame, DIR / "labels.json")


if __name__ == "__main__":
    main()
