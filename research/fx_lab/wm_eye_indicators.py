"""Relate the trader's W/M eye labels, and W/M trade outcomes, to RSI, MACD and ADX.

Exploratory (2026-10-01). All FX-major history has been used before, so any
outcome relationship found here is a hypothesis for a fresh-instrument test,
not a result.

Indicators, computed on mid prices from bars up to the break bar only:
RSI(14) Wilder, MACD(12, 26, 9), ADX(14) with +DI/-DI (Wilder). An M is
mirrored so that a positive value always favours the trade direction.

  rsi_p2        RSI at the second low (W) / 100 - RSI at the second high (M); low = oversold
  rsi_div       RSI(second) - RSI(first), mirrored; > 0 = bullish divergence for a W
  rsi_break     RSI at the break bar, mirrored (W: raw RSI; M: 100 - RSI)
  hist_div_atr  MACD histogram(second) - histogram(first), mirrored, in ATR
  macd_cross    MACD line crossed its signal in the trade direction between the second low and the break
  macd_side     MACD line on the trade side of zero at the break (W: > 0)
  adx_break     ADX at the break bar
  adx_first     ADX at the first low (trend strength into the pattern)
  di_align      (+DI - -DI) at the break, mirrored

Part 1: for the 240 labelled charts, AUC of each indicator for Clear vs Not.
Part 2: every loose candidate in 2005-2014 and 2015-2026 (H1, H4), its trade
outcome with the frozen wm_shape_study exits (taken independently per
signal, no overlap filter), and Spearman correlation and tercile means of each
indicator against net R, for eye patterns and for all candidates, by period.

Run: python -m research.fx_lab.wm_eye_indicators
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.metrics import roc_auc_score

from research.fx_lab.data import MAJORS, bars
from research.fx_lab.engine import atr
from research.fx_lab.wm_eye_study import EXITS, LOOSE, is_eye
from research.fx_lab.wm_level_study import load_holdout
from research.fx_lab.wm_shape_study import TF_SPEC, backtest, confirmed_pivots, pattern_signals

ROOT = Path(__file__).resolve().parents[2]
LABELS = ROOT / "artifacts" / "fx_lab" / "wm_labels"
OUT = ROOT / "artifacts" / "fx_lab" / "wm_eye_indicators_20261001"
FEATURES = ("rsi_p2", "rsi_div", "rsi_break", "hist_div_atr", "macd_cross", "macd_side", "adx_break", "adx_first", "di_align")


def indicators(df: pd.DataFrame) -> pd.DataFrame:
    c, h, l = df.mid_c, df.mid_h, df.mid_l
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    signal = macd.ewm(span=9, adjust=False).mean()
    up, down = h.diff(), -l.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr14 = tr.ewm(alpha=1 / 14, adjust=False).mean()
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / atr14
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / atr14
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / 14, adjust=False).mean()
    return pd.DataFrame({"rsi": rsi, "macd": macd, "signal": signal, "hist": macd - signal,
                         "adx": adx, "plus_di": plus_di, "minus_di": minus_di})


def features(ind: pd.DataFrame, av: np.ndarray, s) -> dict:
    side = s.side
    rsi, hist, macd, sig = (ind[c].to_numpy(float) for c in ("rsi", "hist", "macd", "signal"))
    adx, pdi, mdi = (ind[c].to_numpy(float) for c in ("adx", "plus_di", "minus_di"))
    p1, p2, b = s.first_pivot_i, s.second_pivot_i, s.signal_i
    mirror = (lambda x: x) if side > 0 else (lambda x: 100 - x)
    diff = macd[p2 : b + 1] - sig[p2 : b + 1]
    crossed = bool(np.any(np.diff(np.sign(diff * side)) > 0)) if len(diff) > 1 else False
    return {"rsi_p2": mirror(rsi[p2]), "rsi_div": side * (rsi[p2] - rsi[p1]), "rsi_break": mirror(rsi[b]),
            "hist_div_atr": side * (hist[p2] - hist[p1]) / av[b], "macd_cross": float(crossed),
            "macd_side": float(side * macd[b] > 0), "adx_break": adx[b], "adx_first": adx[p1],
            "di_align": side * (pdi[b] - mdi[b])}


def label_part() -> pd.DataFrame:
    meta = pd.read_csv(LABELS / "meta.csv")
    labels = pd.DataFrame(json.loads((LABELS / "labels.json").read_text()))
    rows = []
    cache = {}
    for m in meta.itertuples():
        if (m.pair, m.tf) not in cache:
            df = bars(m.pair, m.tf)
            cache[(m.pair, m.tf)] = (df, indicators(df), atr(df, 14).bfill().to_numpy(float))
        df, ind, av = cache[(m.pair, m.tf)]
        sig = type("S", (), {"side": 1 if m.kind == "W" else -1, "first_pivot_i": int(m.first_pivot_i),
                             "second_pivot_i": int(m.second_pivot_i), "signal_i": int(m.signal_i)})
        rows.append({"id": m.id, "tf": m.tf, **features(ind, av, sig)})
    data = pd.DataFrame(rows).merge(labels, on="id")
    data.to_csv(OUT / "label_indicators.csv", index=False)
    return data


def outcome_part() -> pd.DataFrame:
    rows = []
    for tf in ("H1", "H4"):
        spec = TF_SPEC[tf]
        for pair in MAJORS:
            recent = bars(pair, tf)
            recent = recent[recent.index >= pd.Timestamp("2015-01-01", tz="UTC")]
            for period, df in (("2005-2014", load_holdout(pair, tf)), ("2015-2026", recent)):
                av = atr(df, 14).bfill().to_numpy(float)
                ind = indicators(df)
                signals = pattern_signals(df, confirmed_pivots(df, 1.0), tolerance=0.75,
                                          confirm_wait=spec["confirm_wait"], **LOOSE[tf])
                for s in signals:
                    trade = backtest(df, pair, [s], hold=spec["hold"], **EXITS[tf])
                    if trade.empty:
                        continue
                    rows.append({"tf": tf, "pair": pair, "period": period, "eye": is_eye(df, s, av),
                                 "net_r": float(trade.net_r.iat[0]), **features(ind, av, s)})
            print(json.dumps({"tf": tf, "pair": pair, "rows": len(rows)}), flush=True)
    data = pd.DataFrame(rows)
    data.to_csv(OUT / "outcome_indicators.csv.gz", index=False, compression="gzip")
    return data


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    labelled = label_part()
    cv = labelled[labelled.label.isin(["clear", "no"])]
    y = cv.label == "clear"
    auc = {f: round(float(roc_auc_score(y, cv[f].fillna(cv[f].median()))), 3) for f in FEATURES}
    medians = labelled.groupby("label")[list(FEATURES)].median().T.round(2)
    print("Part 1: AUC for Clear vs Not (0.5 = no relation; > 0.5 = higher value -> more Clear)")
    print(json.dumps(auc, indent=1))
    print(medians.to_string())

    outcomes = outcome_part()
    rows = []
    for (tf, group, period), part in [((tf, g, p), outcomes[(outcomes.tf == tf) & (outcomes.period == p) & (outcomes.eye if g == "eye" else True)])
                                       for tf in ("H1", "H4") for g in ("eye", "all") for p in ("2005-2014", "2015-2026")]:
        for f in FEATURES:
            x = part[f]
            ok = x.notna()
            rho, pval = spearmanr(x[ok], part.net_r[ok]) if ok.sum() > 10 else (np.nan, np.nan)
            terc = pd.qcut(x[ok].rank(method="first"), 3, labels=False) if f not in ("macd_cross", "macd_side") else x[ok]
            means = part.net_r[ok].groupby(terc).mean().round(3).tolist()
            rows.append({"tf": tf, "group": group, "period": period, "feature": f, "n": int(ok.sum()),
                         "spearman": round(float(rho), 3), "p": round(float(pval), 4), "mean_r_by_bucket": means})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "outcome_relationships.csv", index=False)
    with pd.option_context("display.width", 220, "display.max_rows", 200, "display.max_colwidth", 40):
        print("Part 2: indicator vs trade net R (buckets: terciles low->high, or 0/1 for flags)")
        print(table.to_string(index=False))
    (OUT / "summary.json").write_text(json.dumps({"label_auc": auc}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
