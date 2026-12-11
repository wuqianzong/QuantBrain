"""Do DI-blocked P1/P2 signals precede a large 48-hour move?

The earlier studies measured blocked trades as *trades* in the predicted
direction and found them unprofitable.  This study asks a different question:
does the blocked signal precede a large move at all, and is that move
systematically opposite to the P1/P2 prediction?

For every blocked entry decision it measures, over the next 48 hours:

    MFE  maximum favourable excursion in the predicted direction, in R units
    MAE  maximum adverse excursion (i.e. the opposite direction), in R units
    terminal return in both directions, in pips

and compares the blocked cohort with the admitted cohort and with the
unconditional 48-hour move distribution.  If blocked signals precede large
moves that are reliably opposite to the prediction, a contrarian capture is
worth testing; if they merely precede large moves in both directions, there is
nothing to trade.

Run:
    python3 -m research.oanda_rule_based.blocked_trend_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare
from research.oanda_rule_based.di_session_study import SESSIONS, session_labels

OUT = ROOT / "artifacts/oanda_rule_based/blocked_trend"
H = 576  # 48 hours of M5 bars
PIP = 0.0001
HORIZONS = {"4h": 48, "12h": 144, "24h": 288, "48h": 576}


def forward_max(values: np.ndarray, window: int) -> np.ndarray:
    """At i, the max of values[i : i+window]."""
    return pd.Series(values[::-1]).rolling(window, min_periods=1).max().to_numpy()[::-1]


def forward_min(values: np.ndarray, window: int) -> np.ndarray:
    return pd.Series(values[::-1]).rolling(window, min_periods=1).min().to_numpy()[::-1]


def first_of_run(mask: np.ndarray) -> np.ndarray:
    prev = np.concatenate(([False], mask[:-1]))
    return np.flatnonzero(mask & ~prev)


def _stats(x: np.ndarray) -> dict:
    x = x[np.isfinite(x)]
    if len(x) < 3:
        return {"n": int(len(x)), "mean": None, "t": None}
    sd = float(x.std(ddof=1))
    return {
        "n": int(len(x)),
        "mean": round(float(x.mean()), 2),
        "t": round(float(x.mean() / sd * len(x) ** 0.5), 2) if sd > 0 else None,
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    bid, ask = frame.bid, frame.ask
    bh, bl, bc = (bid[c].to_numpy(float) for c in ("high", "low", "close"))
    ah, al, ac = (ask[c].to_numpy(float) for c in ("high", "low", "close"))
    close = bc

    fmax_bid, fmin_bid = forward_max(bh, H), forward_min(bl, H)
    fmax_ask, fmin_ask = forward_max(ah, H), forward_min(al, H)

    valid = frame.bar_h4 >= 0
    sessions = session_labels(pd.Series(frame.common, index=range(frame.n))).to_numpy()

    def cohort(mask: np.ndarray, profile: int) -> dict:
        bars = first_of_run(mask & valid)
        bars = bars[bars + H < frame.n]
        if profile == 1:
            entry = ac[bars]
            risk = np.abs(frame.nd1_entry[bars] - frame.nd1_stop[bars])
            mfe = (fmax_bid[bars] - entry) / risk
            mae = (entry - fmin_bid[bars]) / risk
            term = {name: (bc[np.minimum(bars + h, frame.n - 1)] - entry) / PIP for name, h in HORIZONS.items()}
        else:
            entry = bc[bars]
            risk = np.abs(frame.nd2_entry[bars] - frame.nd2_stop[bars])
            mfe = (entry - fmin_ask[bars]) / risk
            mae = (fmax_ask[bars] - entry) / risk
            term = {name: (entry - ac[np.minimum(bars + h, frame.n - 1)]) / PIP for name, h in HORIZONS.items()}
        return {
            "bars": bars, "mfe": mfe, "mae": mae, "term": term,
            "session": sessions[bars],
        }

    p1_blocked = (frame.nd1_code > 0) & (frame.di_sign <= 0)
    p1_admitted = (frame.nd1_code > 0) & (frame.di_sign > 0)
    p2_blocked = (frame.nd2_code > 0) & (frame.di_sign >= 0)
    p2_admitted = (frame.nd2_code > 0) & (frame.di_sign < 0)

    cohorts = {
        "P1 blocked": cohort(p1_blocked, 1),
        "P1 admitted": cohort(p1_admitted, 1),
        "P2 blocked": cohort(p2_blocked, 2),
        "P2 admitted": cohort(p2_admitted, 2),
    }

    rows = []
    for name, c in cohorts.items():
        mfe, mae = c["mfe"], c["mae"]
        row = {
            "cohort": name, "n": len(mfe),
            "mean_mfe_R": round(float(np.nanmean(mfe)), 2),
            "mean_mae_R": round(float(np.nanmean(mae)), 2),
            "ratio_mae_mfe": round(float(np.nanmean(mae) / np.nanmean(mfe)), 2) if np.nanmean(mfe) else None,
            "share_opp_bigger": round(float(np.nanmean(mae > mfe)), 3),
        }
        for k in (1, 2, 3, 4):
            row[f"pred_ge{k}R"] = round(float(np.nanmean(mfe >= k)), 3)
            row[f"opp_ge{k}R"] = round(float(np.nanmean(mae >= k)), 3)
        for name_h, values in c["term"].items():
            st = _stats(values)
            row[f"term_{name_h}"] = st["mean"]
            row[f"term_{name_h}_t"] = st["t"]
        rows.append(row)
    table = pd.DataFrame(rows)

    # Unconditional 48h move distribution, sampled on a non-overlapping grid.
    grid = np.flatnonzero(valid)[::48]
    grid = grid[grid + H < frame.n]
    h4_atr = np.asarray(frame.series["H4"].values["atr"], dtype=float)
    risk_u = 1.5 * h4_atr[frame.bar_h4[grid].astype(int)]
    up = (fmax_bid[grid] - bc[grid]) / risk_u
    down = (bc[grid] - fmin_bid[grid]) / risk_u
    uncond = {
        "n": int(len(grid)),
        "mean_up_R": round(float(np.nanmean(up)), 2),
        "mean_down_R": round(float(np.nanmean(down)), 2),
    }
    for k in (1, 2, 3, 4):
        uncond[f"up_ge{k}R"] = round(float(np.nanmean(up >= k)), 3)
        uncond[f"down_ge{k}R"] = round(float(np.nanmean(down >= k)), 3)

    print("\n=== 48h path by cohort (R units, executable-side path) ===")
    print(table[["cohort", "n", "mean_mfe_R", "mean_mae_R", "ratio_mae_mfe", "share_opp_bigger"]].to_string(index=False))
    print("\n=== reach probability ===")
    print(table[["cohort", "n", "pred_ge1R", "pred_ge2R", "pred_ge3R", "opp_ge1R", "opp_ge2R", "opp_ge3R"]].to_string(index=False))
    print("\n=== terminal return in the predicted direction (pips) ===")
    print(table[["cohort", "n"] + [f"term_{h}" for h in HORIZONS] + [f"term_{h}_t" for h in HORIZONS]].to_string(index=False))
    print("\n=== unconditional 48h move distribution (non-overlapping sample) ===")
    print(json.dumps(uncond, indent=2))

    # Session breakdown for the blocked cohorts.
    srows = []
    for name in ("P1 blocked", "P2 blocked"):
        c = cohorts[name]
        for s in SESSIONS:
            mask = c["session"] == s
            if mask.sum() < 10:
                continue
            srows.append({
                "cohort": name, "session": s, "n": int(mask.sum()),
                "mean_mfe_R": round(float(np.nanmean(c["mfe"][mask])), 2),
                "mean_mae_R": round(float(np.nanmean(c["mae"][mask])), 2),
                "ratio_mae_mfe": round(float(np.nanmean(c["mae"][mask]) / np.nanmean(c["mfe"][mask])), 2),
                "share_opp_bigger": round(float(np.nanmean(c["mae"][mask] > c["mfe"][mask])), 3),
                "term_48h": _stats(c["term"]["48h"][mask])["mean"],
                "term_48h_t": _stats(c["term"]["48h"][mask])["t"],
            })
    stable = pd.DataFrame(srows)
    print("\n=== blocked cohorts by session ===")
    print(stable.to_string(index=False))

    (OUT / "cohorts.csv").write_text(table.to_csv(index=False), encoding="utf-8")
    (OUT / "sessions.csv").write_text(stable.to_csv(index=False), encoding="utf-8")
    (OUT / "unconditional.json").write_text(json.dumps(uncond, indent=2), encoding="utf-8")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
