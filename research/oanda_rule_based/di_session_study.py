"""Does the H4 DI[-2] gate work differently in the Asian, European, and US sessions?

Cohort diagnostic.  Three replay variants are produced once:

    baseline    production EUR/USD gate (DI[-2] sign must match the profile)
    no_di       identical entry except the DI sign test is removed
    blocked_all the cohort DI currently rejects (all other entry rules pass)

Each trade is then attributed to the market session in control at its entry
time, so the table answers: in which session is the cohort DI rejects actually
worse than the cohort it admits?

Session definition is DST-aware local business hours, not fixed UTC blocks:

    ASIA   Tokyo 09:00-17:59 local
    EUROPE London 08:00-16:59 local
    US     New York 08:00-16:59 local
    OFF    none of the above

When sessions overlap the later session is treated as in control (US over
Europe over Asia), which matches the liquidity handoff.

Run:
    python3 -m research.oanda_rule_based.di_session_study
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import (
    _run_tasks,
    prepare,
)

OUT = ROOT / "artifacts/oanda_rule_based/di_session"
WINDOWS = {
    "discovery": ("2015-04-01", "2021-01-01"),
    "validation": ("2021-01-01", "2024-01-01"),
    "untouched": ("2024-01-01", "2026-09-04"),
}
SESSIONS = ("ASIA", "EUROPE", "US", "OFF")


def session_labels(times: pd.Series) -> pd.Series:
    idx = pd.DatetimeIndex(times)
    tokyo = idx.tz_convert("Asia/Tokyo").hour
    london = idx.tz_convert("Europe/London").hour
    ny = idx.tz_convert("America/New_York").hour
    us = (ny >= 8) & (ny < 17)
    eu = (london >= 8) & (london < 17)
    asia = (tokyo >= 9) & (tokyo < 18)
    labels = np.where(us, "US", np.where(eu, "EUROPE", np.where(asia, "ASIA", "OFF")))
    return pd.Series(labels, index=times.index)


def _metrics(pnl_r: pd.Series, pnl_usd: pd.Series) -> dict:
    n = len(pnl_r)
    if n == 0:
        return {"trades": 0}
    gains = float(pnl_usd[pnl_usd > 0].sum())
    losses = float(-pnl_usd[pnl_usd < 0].sum())
    eq = pnl_r.cumsum()
    dd = float(-(eq - eq.cummax()).min())
    sd = float(pnl_r.std(ddof=1)) if n > 1 else 0.0
    return {
        "trades": n,
        "net_r": round(float(pnl_r.sum()), 2),
        "net_usd": round(float(pnl_usd.sum()), 2),
        "r_per_trade": round(float(pnl_r.mean()), 3),
        "pf": round(gains / losses, 3) if losses else 99.9,
        "win": round(float((pnl_usd > 0).mean()), 3),
        "dd_r": round(dd, 2),
        "t": round(float(pnl_r.mean() / sd * n ** 0.5), 2) if sd > 0 else 0.0,
    }


def _window_mask(ledger: pd.DataFrame, window: str) -> pd.Series:
    start, end = WINDOWS[window]
    entry = pd.to_datetime(ledger["entry_time"], utc=True)
    return (entry >= pd.Timestamp(start, tz="UTC")) & (entry < pd.Timestamp(end, tz="UTC"))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    tasks = [("baseline", None, 0), ("no_di", None, 0), ("blocked_all", None, 0)]
    ledgers: dict[str, pd.DataFrame] = {}
    for task, _, ledger in _run_tasks(tasks, frame, 3):
        ledgers[task[0]] = ledger
        ledger.assign(session=session_labels(ledger["entry_time"]).values).to_csv(
            OUT / f"{task[0]}.csv.gz", index=False
        )
        print(f"replayed {task[0]}: {len(ledger)} trades", flush=True)

    rows = []
    for mode, ledger in ledgers.items():
        ledger = ledger.assign(session=session_labels(ledger["entry_time"]).values)
        for window in WINDOWS:
            sub = ledger[_window_mask(ledger, window)]
            for session in SESSIONS:
                part = sub[sub.session == session]
                m = _metrics(part.net_r.astype(float), part.net_usd.astype(float))
                rows.append({"window": window, "mode": mode, "session": session, **m})

    table = pd.DataFrame(rows)
    table.to_csv(OUT / "session_metrics.csv", index=False)

    for window in WINDOWS:
        w = table[table.window == window]
        print(f"\n=== {window} ===")
        pivot = w.pivot(index="session", columns="mode", values=["trades", "net_r", "r_per_trade", "t"])
        pivot = pivot.reindex(SESSIONS)
        print(pivot.to_string())

    # Session-level verdict: how much worse is the rejected cohort than the admitted one?
    verdict = []
    for window in WINDOWS:
        b = table[(table["window"] == window) & (table["mode"] == "baseline")].set_index("session")
        k = table[(table["window"] == window) & (table["mode"] == "blocked_all")].set_index("session")
        for session in SESSIONS:
            if session not in b.index or b.loc[session, "trades"] == 0 or k.loc[session, "trades"] == 0:
                continue
            verdict.append({
                "window": window,
                "session": session,
                "admitted_trades": int(b.loc[session, "trades"]),
                "admitted_r_per_trade": b.loc[session, "r_per_trade"],
                "blocked_trades": int(k.loc[session, "trades"]),
                "blocked_r_per_trade": k.loc[session, "r_per_trade"],
                "gate_edge": round(float(b.loc[session, "r_per_trade"] - k.loc[session, "r_per_trade"]), 3),
            })
    v = pd.DataFrame(verdict)
    v.to_csv(OUT / "gate_edge.csv", index=False)
    print("\n=== DI gate edge by session (admitted R/trade minus blocked R/trade) ===")
    print(v.pivot(index="session", columns="window", values="gate_edge").reindex(SESSIONS).to_string())
    (OUT / "session_metrics.json").write_text(table.to_json(orient="records", indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
