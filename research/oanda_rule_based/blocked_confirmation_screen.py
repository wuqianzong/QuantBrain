"""Which confirmation actually predicts that a DI-blocked signal becomes a trend?

Screen, not a strategy test.  For every DI-blocked P1/P2 signal it labels the
outcome (+3R before -1R within 60 H4 bars, in the signal direction) and then
asks two questions:

A. Static: which condition *at the blocked bar* separates the winners?
   (H4 ADX, DI spread, RSI, ATR regime, distance from EMA200; M5/M15 RSI and
   MACD; session.)

B. Dynamic: which *subsequent confirmation* separates them?
   (DI flip, price breakout, M5 MACD cross, RSI-50 reclaim, H4 EMA50 reclaim.)

Discrimination is measured with AUC (0.5 = no information) and with the +3R
rate in the top versus bottom tercile of each feature.  Dynamic confirmations
are reported as a lift over the unconditional blocked rate, measured from the
confirmation bar.

Everything here is in-sample; the point is to rank candidates for a later
out-of-sample test, not to select a production rule.

Run:
    python3 -m research.oanda_rule_based.blocked_confirmation_screen
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.blocked_trend_study import first_of_run
from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare
from research.oanda_rule_based.di_session_study import session_labels

OUT = ROOT / "artifacts/oanda_rule_based/blocked_watchlist"
H4 = 48
WINDOW = 24 * H4          # confirmation window
HORIZON = 60 * H4         # outcome horizon


def _fwd_max(v, w):
    return pd.Series(v[::-1]).rolling(w, min_periods=1).max().to_numpy()[::-1]


def _fwd_min(v, w):
    return pd.Series(v[::-1]).rolling(w, min_periods=1).min().to_numpy()[::-1]


def _auc(score, label):
    pos, neg = score[label == 1], score[label == 0]
    if len(pos) < 5 or len(neg) < 5:
        return np.nan
    ranks = stats.rankdata(np.concatenate([pos, neg]))
    return float((ranks[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    f = prepare()
    bc = f.bid.close.to_numpy(float); bh = f.bid.high.to_numpy(float); bl = f.bid.low.to_numpy(float)
    ac = f.ask.close.to_numpy(float); al = f.ask.low.to_numpy(float)
    di = f.di_sign.astype(int)
    valid = f.bar_h4 >= 0
    sessions = session_labels(pd.Series(f.common, index=range(f.n))).to_numpy()

    m5 = f.series["M5"].values
    m15 = f.series["M15"].values
    h4 = f.series["H4"].values
    m5_rsi = np.asarray(m5["rsi"], float); m5_macd = np.asarray(m5["macd"], float)
    m5_sig = np.asarray(m5["macd_signal"], float); m5_hist = np.asarray(m5["macd_histogram"], float)
    m5_sma = np.asarray(m5["sma_25"], float); m5_atr = np.asarray(m5["atr"], float)
    m15_rsi = np.asarray(m15["rsi"], float); m15_hist = np.asarray(m15["macd_histogram"], float)
    h4_adx = np.asarray(h4["adx_main"], float); h4_plus = np.asarray(h4["adx_plus_di"], float)
    h4_minus = np.asarray(h4["adx_minus_di"], float); h4_rsi = np.asarray(h4["rsi"], float)
    h4_atr = np.asarray(h4["atr"], float); h4_close = f.h4.close.to_numpy(float)
    h4_ema200 = np.asarray(h4["ema_200"], float); h4_ema50 = np.asarray(h4["ema_50"], float)
    h4_atr_med = pd.Series(h4_atr).rolling(200, min_periods=50).median().to_numpy()

    fmax_bid = _fwd_max(bh, HORIZON); fmin_ask = _fwd_min(al, HORIZON)

    rows = []
    for cohort, mask, prof in (
        ("P1 blocked", (f.nd1_code > 0) & (f.di_sign <= 0), 1),
        ("P2 blocked", (f.nd2_code > 0) & (f.di_sign >= 0), 2),
    ):
        bars = first_of_run(mask & valid)
        bars = bars[bars + HORIZON < f.n]
        direction = 1 if prof == 1 else -1
        for b in bars:
            hi = int(f.bar_h4[b]); mi = int(f.bar_m15[b])
            if prof == 1:
                entry = ac[b]; risk = abs(f.nd1_entry[b] - f.nd1_stop[b])
                mfe = (fmax_bid[b] - entry) / risk
            else:
                entry = bc[b]; risk = abs(f.nd2_entry[b] - f.nd2_stop[b])
                mfe = (entry - fmin_ask[b]) / risk
            if risk <= 0:
                continue
            label = int(mfe >= 3)
            row = {
                "cohort": cohort, "bar": int(b), "label_3R": label, "session": sessions[b],
                "h4_adx": h4_adx[hi], "h4_di_spread": abs(h4_plus[hi] - h4_minus[hi]),
                "h4_rsi": h4_rsi[hi], "h4_atr_regime": h4_atr[hi] / h4_atr_med[hi] if h4_atr_med[hi] else np.nan,
                "h4_close_ema200_atr": (h4_close[hi] - h4_ema200[hi]) / h4_atr[hi] if h4_atr[hi] else np.nan,
                "m5_rsi": m5_rsi[b], "m5_hist": m5_hist[b],
                "m5_dist_sma25_atr": (bc[b] - m5_sma[b]) / m5_atr[b] if m5_atr[b] else np.nan,
                "m15_rsi": m15_rsi[mi], "m15_hist": m15_hist[mi],
            }
            # dynamic confirmations: first occurrence within the window
            end = min(b + WINDOW, f.n - HORIZON - 1)
            conf = {"di_flip": None, "breakout": None, "m5_macd_cross": None,
                    "rsi50": None, "h4_ema50": None}
            for j in range(b + 1, end + 1):
                if conf["di_flip"] is None and di[j] == direction:
                    conf["di_flip"] = j
                if conf["breakout"] is None and ((direction > 0 and bh[j] > bh[b]) or (direction < 0 and bl[j] < bl[b])):
                    conf["breakout"] = j
                if conf["m5_macd_cross"] is None:
                    up = m5_macd[j] > m5_sig[j] and m5_macd[j - 1] <= m5_sig[j - 1]
                    dn = m5_macd[j] < m5_sig[j] and m5_macd[j - 1] >= m5_sig[j - 1]
                    if (direction > 0 and up) or (direction < 0 and dn):
                        conf["m5_macd_cross"] = j
                if conf["rsi50"] is None:
                    if (direction > 0 and m5_rsi[j] > 50 >= m5_rsi[j - 1]) or (direction < 0 and m5_rsi[j] < 50 <= m5_rsi[j - 1]):
                        conf["rsi50"] = j
                if conf["h4_ema50"] is None and f.bar_h4[j] >= 0:
                    k = int(f.bar_h4[j])
                    if (direction > 0 and h4_close[k] > h4_ema50[k]) or (direction < 0 and h4_close[k] < h4_ema50[k]):
                        conf["h4_ema50"] = j
            row["n_conf"] = int(sum(v is not None for v in conf.values()))
            for name, j in conf.items():
                if j is None:
                    row[f"{name}_ok"] = 0
                    row[f"{name}_mfe3"] = np.nan
                    continue
                if prof == 1:
                    e2 = ac[j]; mfe2 = (fmax_bid[j] - e2) / risk
                else:
                    e2 = bc[j]; mfe2 = (e2 - fmin_ask[j]) / risk
                row[f"{name}_ok"] = 1
                row[f"{name}_mfe3"] = int(mfe2 >= 3)
            rows.append(row)
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "screen_detail.csv.gz", index=False)

    static = ["h4_adx", "h4_di_spread", "h4_rsi", "h4_atr_regime", "h4_close_ema200_atr",
              "m5_rsi", "m5_hist", "m5_dist_sma25_atr", "m15_rsi", "m15_hist"]
    print("=== A. static conditions at the blocked bar (AUC for +3R) ===")
    out = []
    for cohort, g in d.groupby("cohort"):
        for feat in static:
            x = g[feat].to_numpy(float); y = g.label_3R.to_numpy()
            ok = np.isfinite(x)
            if ok.sum() < 50:
                continue
            a = _auc(x[ok], y[ok])
            if not np.isfinite(a):
                continue
            q = g.loc[ok, feat].quantile([1 / 3, 2 / 3]).to_numpy()
            lo = g[ok][g.loc[ok, feat] <= q[0]].label_3R.mean()
            hi = g[ok][g.loc[ok, feat] >= q[1]].label_3R.mean()
            out.append({"cohort": cohort, "feature": feat, "auc": round(a, 3),
                        "top_tercile_3R": round(float(hi), 3), "bottom_tercile_3R": round(float(lo), 3),
                        "spread": round(float(hi - lo), 3)})
    st = pd.DataFrame(out).sort_values(["cohort", "auc"], key=lambda s: s.abs() if s.name == "auc" else s)
    print(st.sort_values(["cohort", "spread"], ascending=[True, False]).to_string(index=False))

    print("\n=== B. dynamic confirmations (lift over unconditional blocked rate) ===")
    dyn = ["di_flip", "breakout", "m5_macd_cross", "rsi50", "h4_ema50"]
    out = []
    for cohort, g in d.groupby("cohort"):
        base = g.label_3R.mean()
        for name in dyn:
            ok = g[f"{name}_ok"] == 1
            sub = g[ok & g[f"{name}_mfe3"].notna()]
            if len(sub) < 40:
                continue
            rate = float(sub[f"{name}_mfe3"].mean())
            out.append({"cohort": cohort, "confirmation": name, "n": len(sub),
                        "confirm_rate": round(float(ok.mean()), 3),
                        "confirmed_3R": round(rate, 3), "base_3R": round(float(base), 3),
                        "lift": round(rate / base, 2) if base else np.nan})
    dy = pd.DataFrame(out)
    print(dy.sort_values(["cohort", "lift"], ascending=[True, False]).to_string(index=False))

    print("\n=== C. session baseline ===")
    print(d.groupby(["cohort", "session"]).label_3R.agg(["count", "mean"]).round(3).to_string())

    st.to_csv(OUT / "static_screen.csv", index=False)
    dy.to_csv(OUT / "dynamic_screen.csv", index=False)
    (OUT / "screen_summary.json").write_text(json.dumps({"static": out, "dynamic": out}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
