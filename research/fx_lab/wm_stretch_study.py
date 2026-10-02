"""W/M as a reversal after an overstretched move (exploratory, 2026-10-01).

User hypothesis: a double bottom (top) should work when the move into it was
overstretched. Readings are taken at the pattern, not at the break, with
thresholds fixed before the run (an M is mirrored):

  ma_stretch_atr  EMA(50) minus the pattern's lowest low, in ATR, at the lower pivot   extreme: >= 2.0
  macd_pct        percentile of the MACD(12,26,9) line at the first low within its     extreme: <= 0.10
                  previous 250 bars (M: 1 - percentile)
  di_gap          -DI minus +DI at the first low (M: +DI minus -DI)                     extreme: >= 20
  rsi_extreme     lowest RSI(14) between the two lows (M: 100 - highest)               extreme: <= 30
  stretch_score   number of the four readings at their extreme (0-4)

Same candidates and outcomes as wm_eye_indicators (frozen wm_shape_study exits,
each signal taken independently). All FX-major history has been used before:
any positive finding is a hypothesis for a test on instruments not yet used,
not a result.

Run: python -m research.fx_lab.wm_stretch_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from research.fx_lab.data import MAJORS, bars
from research.fx_lab.engine import atr
from research.fx_lab.wm_eye_indicators import LABELS, indicators
from research.fx_lab.wm_eye_study import EXITS, LOOSE, is_eye
from research.fx_lab.wm_level_study import load_holdout
from research.fx_lab.wm_shape_study import TF_SPEC, backtest, confirmed_pivots, pattern_signals

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "fx_lab" / "wm_stretch_study_20261001"
THRESHOLDS = {"ma_stretch_atr": (">=", 2.0), "macd_pct": ("<=", 0.10), "di_gap": (">=", 20.0), "rsi_extreme": ("<=", 30.0)}


def prepare(df: pd.DataFrame) -> dict:
    ind = indicators(df)
    macd = ind.macd
    pct = macd.rolling(250, min_periods=250).apply(lambda w: (w[:-1] < w[-1]).mean(), raw=True)
    return {"ind": ind, "ema50": df.mid_c.ewm(span=50, adjust=False).mean().to_numpy(float),
            "macd_pct": pct.to_numpy(float), "av": atr(df, 14).bfill().to_numpy(float),
            "low": df.mid_l.to_numpy(float), "high": df.mid_h.to_numpy(float)}


def stretch(p: dict, s) -> dict:
    side, p1, p2 = s.side, s.first_pivot_i, s.second_pivot_i
    ind = p["ind"]
    rsi, pdi, mdi = (ind[c].to_numpy(float) for c in ("rsi", "plus_di", "minus_di"))
    if side > 0:
        k = p1 if p["low"][p1] <= p["low"][p2] else p2
        ma = (p["ema50"][k] - p["low"][k]) / p["av"][k]
        macd = p["macd_pct"][p1]
        di = mdi[p1] - pdi[p1]
        r = np.nanmin(rsi[p1 : p2 + 1])
    else:
        k = p1 if p["high"][p1] >= p["high"][p2] else p2
        ma = (p["high"][k] - p["ema50"][k]) / p["av"][k]
        macd = 1 - p["macd_pct"][p1]
        di = pdi[p1] - mdi[p1]
        r = 100 - np.nanmax(rsi[p1 : p2 + 1])
    row = {"ma_stretch_atr": ma, "macd_pct": macd, "di_gap": di, "rsi_extreme": r}
    flags = {f"{k}_x": (v >= t if op == ">=" else v <= t) if not np.isnan(v) else False
             for k, (op, t) in THRESHOLDS.items() for v in [row[k]]}
    row.update(flags)
    row["stretch_score"] = int(sum(flags.values()))
    return row


def outcomes() -> pd.DataFrame:
    rows = []
    for tf in ("H1", "H4"):
        spec = TF_SPEC[tf]
        for pair in MAJORS:
            recent = bars(pair, tf)
            recent = recent[recent.index >= pd.Timestamp("2015-01-01", tz="UTC")]
            for period, df in (("2005-2014", load_holdout(pair, tf)), ("2015-2026", recent)):
                p = prepare(df)
                for s in pattern_signals(df, confirmed_pivots(df, 1.0), tolerance=0.75,
                                         confirm_wait=spec["confirm_wait"], **LOOSE[tf]):
                    trade = backtest(df, pair, [s], hold=spec["hold"], **EXITS[tf])
                    if not trade.empty:
                        rows.append({"tf": tf, "pair": pair, "period": period, "eye": is_eye(df, s, p["av"]),
                                     "net_r": float(trade.net_r.iat[0]), **stretch(p, s)})
            print(json.dumps({"tf": tf, "pair": pair, "rows": len(rows)}), flush=True)
    return pd.DataFrame(rows)


def cell(part: pd.DataFrame) -> str:
    if len(part) < 15:
        return f"n={len(part)}"
    r = part.net_r
    t = r.mean() / r.std(ddof=1) * np.sqrt(len(r))
    return f"{r.mean():+.3f} (t {t:+.1f}, n {len(r)})"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = outcomes()
    data.to_csv(OUT / "stretch_outcomes.csv.gz", index=False, compression="gzip")
    conditions = {"baseline (all in group)": lambda d: d.net_r == d.net_r,
                  **{f"{k} extreme": (lambda d, k=k: d[f"{k}_x"]) for k in THRESHOLDS},
                  "stretch score >= 2": lambda d: d.stretch_score >= 2,
                  "stretch score >= 3": lambda d: d.stretch_score >= 3,
                  "stretch score = 0": lambda d: d.stretch_score == 0}
    rows = []
    for tf in ("H1", "H4"):
        for group in ("eye", "all"):
            for name, cond in conditions.items():
                row = {"tf": tf, "group": group, "condition": name}
                for period in ("2005-2014", "2015-2026"):
                    part = data[(data.tf == tf) & (data.period == period) & (data.eye if group == "eye" else True)]
                    row[period] = cell(part[cond(part)])
                rows.append(row)
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "stretch_table.csv", index=False)
    with pd.option_context("display.width", 200, "display.max_rows", 100, "display.max_colwidth", 40):
        print(table.to_string(index=False))
    # How the user's labels relate to stretch.
    meta = pd.read_csv(LABELS / "meta.csv")
    labels = pd.DataFrame(json.loads((LABELS / "labels.json").read_text()))
    cache, lab_rows = {}, []
    for m in meta.itertuples():
        if (m.pair, m.tf) not in cache:
            cache[(m.pair, m.tf)] = prepare(bars(m.pair, m.tf))
        s = type("S", (), {"side": 1 if m.kind == "W" else -1, "first_pivot_i": int(m.first_pivot_i),
                           "second_pivot_i": int(m.second_pivot_i)})
        lab_rows.append({"id": m.id, **stretch(cache[(m.pair, m.tf)], s)})
    lab = pd.DataFrame(lab_rows).merge(labels, on="id")
    cv = lab[lab.label.isin(["clear", "no"])]
    y = cv.label == "clear"
    auc = {k: round(float(roc_auc_score(y, cv[k].fillna(cv[k].median()))), 3) for k in (*THRESHOLDS, "stretch_score")}
    print("label AUC (Clear vs Not):", json.dumps(auc))
    print(lab.groupby("label")[[*THRESHOLDS, "stretch_score"]].median().round(2).to_string())


if __name__ == "__main__":
    main()
