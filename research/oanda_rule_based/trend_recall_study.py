"""Where do the missed trends go? Recall and miss decomposition for EUR/USD.

For every catchable H4 trend -- +3R before -1R within 60 H4 bars, R = 1.5 x
H4 ATR, both directions, non-overlapping -- this measures whether a production
P1/P2 signal appeared in the same direction early in the trend, and if not,
which stage rejected it.

Miss decomposition
    captured        a production P1/P2 signal fired within K H4 bars
    di_blocked      every other gate passed (no-DI decision exists) but the
                    H4 DI sign blocked the trade
    no_signal       the M5/M15 trigger or another gate never produced a no-DI
                    decision, so the miss is not a DI problem

That split matters: if most misses are `di_blocked`, relaxing the gate is the
lever. If most are `no_signal`, a second entry family is needed.

Run:
    python3 -m research.oanda_rule_based.trend_recall_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT, load_h4, load_m15
from research.oanda_rule_based.cross_pair_gate_study import prepare

OUT = ROOT / "artifacts/oanda_rule_based/trend_recall"
HORIZON_H4 = 60          # ~10 trading days
STOP_ATR = 1.5
TARGET_R = 3.0
K_H4 = (6, 12, 24)       # how soon after the trend start an entry must appear
BARS_PER_H4 = 48         # M5 bars in four hours


def find_trends(h4: pd.DataFrame, atr_values: np.ndarray, horizon: int = HORIZON_H4) -> list[dict]:
    high = h4.high.to_numpy(float)
    low = h4.low.to_numpy(float)
    close = h4.close.to_numpy(float)
    n = len(h4)
    trends = []
    i = 0
    while i < n - horizon:
        if not np.isfinite(atr_values[i]) or atr_values[i] <= 0:
            i += 1
            continue
        risk = STOP_ATR * atr_values[i]
        entry = close[i]
        up_tp, up_sl = entry + TARGET_R * risk, entry - risk
        dn_tp, dn_sl = entry - TARGET_R * risk, entry + risk
        up_hit = dn_hit = None
        for j in range(i + 1, min(i + horizon, n)):
            if up_hit is None:
                if low[j] <= up_sl:
                    up_hit = ("stop", j)
                elif high[j] >= up_tp:
                    up_hit = ("target", j)
            if dn_hit is None:
                if high[j] >= dn_sl:
                    dn_hit = ("stop", j)
                elif low[j] <= dn_tp:
                    dn_hit = ("target", j)
            if up_hit is not None and dn_hit is not None:
                break
        for direction, hit in (("up", up_hit), ("down", dn_hit)):
            if hit is not None and hit[0] == "target":
                trends.append({"h4_index": int(i), "direction": direction,
                               "end_h4": int(hit[1]), "duration_h4": int(hit[1] - i),
                               "r_multiple": TARGET_R})
                i = hit[1]  # non-overlapping: continue after the resolved trend
                break
        i += 1
    return trends


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    h4 = load_h4("EUR_USD", load_m15("EUR_USD"))
    atr_h4 = np.asarray(frame.series["H4"].values["atr"], dtype=float)
    h4_atr = atr_h4[: len(h4)] if len(atr_h4) >= len(h4) else None
    # The frame's H4 series starts at the warmup boundary; rebuild ATR on the raw H4 frame.
    from quantbrain.market.indicators import atr as atr_indicator
    raw_atr = np.asarray(atr_indicator(h4.high.tolist(), h4.low.tolist(), h4.close.tolist(), 14), dtype=float)

    trends = find_trends(h4, raw_atr)
    print(f"catchable +3R trends: {len(trends)} "
          f"(up {sum(t['direction']=='up' for t in trends)}, down {sum(t['direction']=='down' for t in trends)})")
    durations = pd.Series([t["duration_h4"] for t in trends])
    print(f"duration H4 bars: median {durations.median():.1f}, mean {durations.mean():.1f}")

    m5_ts = pd.DatetimeIndex(frame.common)
    rows = []
    for t in trends:
        i = t["h4_index"]
        close_time = h4.index[i] + pd.Timedelta(hours=4)
        start = int(np.searchsorted(m5_ts, close_time, side="left"))
        if start >= frame.n:
            continue
        want_p1 = t["direction"] == "up"
        for k in K_H4:
            end = min(start + k * BARS_PER_H4, frame.n)
            sl = slice(start, end)
            prod = (frame.nd1_code[sl] > 0) & (frame.di_sign[sl] > 0) if want_p1 else (frame.nd2_code[sl] > 0) & (frame.di_sign[sl] < 0)
            nodi = frame.nd1_code[sl] > 0 if want_p1 else frame.nd2_code[sl] > 0
            di = frame.di_sign[sl]
            di_ok = di > 0 if want_p1 else di < 0
            reason = "captured" if prod.any() else ("di_blocked" if (nodi & ~di_ok).any() else "no_signal")
            rows.append({"direction": t["direction"], "duration_h4": t["duration_h4"], "k": k,
                         "captured": bool(prod.any()), "reason": reason})
    detail = pd.DataFrame(rows)
    detail.to_csv(OUT / "recall_detail.csv", index=False)

    print("\n=== recall by entry window ===")
    for k in K_H4:
        sub = detail[detail.k == k]
        print(f"K={k:2d} H4 bars (~{k*4}h): captured {sub.captured.mean():.1%}  "
              f"n={len(sub)}  miss reasons {sub[~sub.captured].reason.value_counts().to_dict()}")

    print("\n=== by direction, K=12 ===")
    sub = detail[(detail.k == 12)]
    print(sub.groupby("direction").captured.mean().round(3).to_string())
    print(sub.groupby(["direction", "reason"]).size().to_string())

    # How much of the trend notional would a high-recall entry need to catch?
    print("\n=== interpretation ===")
    print("captured = production P1/P2 signal same-direction within the window")
    print("di_blocked = all other entry gates passed but DI rejected it")
    print("no_signal = the M5/M15 trigger or another gate never fired")
    (OUT / "summary.json").write_text(json.dumps({
        "trends": len(trends),
        "by_direction": {d: sum(t["direction"] == d for t in trends) for d in ("up", "down")},
        "median_duration_h4": float(durations.median()),
        "recall": {f"K{k}": float(detail[detail.k == k].captured.mean()) for k in K_H4},
        "miss_reason_K12": detail[(detail.k == 12) & (~detail.captured)].reason.value_counts().to_dict(),
    }, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
