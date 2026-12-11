"""Significance tests for the DI gate's session edge.

Loads the ledgers written by `di_session_study` and tests, per session and
window, whether the cohort DI admits earns a different R per trade than the
cohort it rejects.  Welch's unequal-variance t-test; the sign convention is
admitted minus blocked, so a positive number means the gate helped.

Run:
    python3 -m research.oanda_rule_based.di_session_tests
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from research.oanda_rule_based.cross_pair_common import ROOT

OUT = ROOT / "artifacts/oanda_rule_based/di_session"
WINDOWS = {
    "discovery": ("2015-04-01", "2021-01-01"),
    "validation": ("2021-01-01", "2024-01-01"),
    "untouched": ("2024-01-01", "2026-09-04"),
}
SESSIONS = ("ASIA", "EUROPE", "US", "OFF")


def _utc_blocks(times: pd.Series) -> pd.Series:
    """Fixed-UTC robustness definition: Asia 00-07, Europe 08-12, US 13-20."""
    h = pd.DatetimeIndex(times).hour
    labels = np.where((h <= 7), "ASIA", np.where((h <= 12), "EUROPE", np.where((h <= 20), "US", "OFF")))
    return pd.Series(labels, index=times.index)


def _load(mode: str) -> pd.DataFrame:
    frame = pd.read_csv(OUT / f"{mode}.csv.gz", parse_dates=["entry_time"])
    frame["entry_time"] = pd.to_datetime(frame["entry_time"], utc=True)
    return frame


def main() -> None:
    base, blocked = _load("baseline"), _load("blocked_all")
    rows = []
    for window, (start, end) in WINDOWS.items():
        for session in SESSIONS:
            for label, s, b in (("dst", "session", "session"),):
                bb = base[(base.entry_time >= start) & (base.entry_time < end) & (base["session"] == session)]
                kk = blocked[(blocked.entry_time >= start) & (blocked.entry_time < end) & (blocked["session"] == session)]
                if len(bb) < 5 or len(kk) < 5:
                    continue
                t, p = stats.ttest_ind(bb.net_r, kk.net_r, equal_var=False)
                rows.append({
                    "window": window, "session": session, "definition": label,
                    "admitted_n": len(bb), "blocked_n": len(kk),
                    "admitted_r": round(float(bb.net_r.mean()), 3),
                    "blocked_r": round(float(kk.net_r.mean()), 3),
                    "edge": round(float(bb.net_r.mean() - kk.net_r.mean()), 3),
                    "t": round(float(t), 2), "p": round(float(p), 3),
                })
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "gate_edge_tests.csv", index=False)
    print("\n=== DI gate edge with Welch test (admitted minus blocked R/trade) ===")
    print(out.to_string(index=False))

    # Robustness: fixed-UTC session blocks, no DST awareness.
    robust = []
    for window, (start, end) in WINDOWS.items():
        for session in SESSIONS:
            for frame, mode in ((base, "baseline"), (blocked, "blocked_all")):
                pass
            bb = base[(base.entry_time >= start) & (base.entry_time < end)].copy()
            kk = blocked[(blocked.entry_time >= start) & (blocked.entry_time < end)].copy()
            bb["blk"] = _utc_blocks(bb.entry_time).values
            kk["blk"] = _utc_blocks(kk.entry_time).values
            b2, k2 = bb[bb.blk == session], kk[kk.blk == session]
            if len(b2) < 5 or len(k2) < 5:
                continue
            robust.append({
                "window": window, "session": session,
                "admitted_n": len(b2), "blocked_n": len(k2),
                "edge": round(float(b2.net_r.mean() - k2.net_r.mean()), 3),
            })
    r = pd.DataFrame(robust)
    print("\n=== robustness: fixed-UTC blocks, edge only ===")
    print(r.pivot(index="session", columns="window", values="edge").reindex(SESSIONS).to_string())
    r.to_csv(OUT / "gate_edge_utc_blocks.csv", index=False)
    (OUT / "gate_edge_tests.json").write_text(out.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
