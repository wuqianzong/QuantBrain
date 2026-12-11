"""Exploratory: a session-conditional DI gate.

The cohort diagnostic found the DI gate's edge is most consistent for US-session
entries and unstable for European-session entries.  This script tests the
operational implication directly: enforce DI only in the sessions where it has
shown an edge, and drop it elsewhere (admitting the no-DI cohort there).

Variants
    di_on_us        DI enforced only for entries in the US session
    di_on_us_asia   DI enforced in the US and Asian sessions
    di_on_not_eu    DI enforced everywhere except the European session

The selection is exploratory: all three windows have already been inspected in
the cohort diagnostic, so this cannot be treated as a clean out-of-sample test.
It is reported to bound how much a session rule could plausibly be worth.

Run:
    python3 -m research.oanda_rule_based.di_session_gate
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from research.oanda_rule_based.cross_pair_common import ROOT
from research.oanda_rule_based.cross_pair_gate_study import prepare, simulate, window_metrics
from research.oanda_rule_based.di_session_study import SESSIONS, session_labels

OUT = ROOT / "artifacts/oanda_rule_based/di_session"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    frame = prepare()
    times = pd.Series(frame.common, index=range(frame.n))
    labels = session_labels(times).to_numpy()
    print("bar session shares:", {s: round(float((labels == s).mean()), 3) for s in SESSIONS}, flush=True)

    variants = {
        "baseline": None,
        "di_on_us": (labels == "US"),
        "di_on_us_asia": (labels == "US") | (labels == "ASIA"),
        "di_on_not_eu": (labels != "EUROPE"),
    }
    report = {}
    for name, mask in variants.items():
        ledger = simulate(frame, "baseline", di_on=None if mask is None else mask)
        report[name] = window_metrics(ledger)
        print(f"done {name}: {len(ledger)} trades", flush=True)

    rows = []
    for name, w in report.items():
        for window, m in w.items():
            rows.append({"variant": name, "window": window, **m})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "session_conditional_gate.csv", index=False)
    print("\n=== session-conditional DI gate ===")
    print(table[["variant", "window", "trades", "net_r", "net_usd", "pf", "max_dd_r", "t_stat"]].to_string(index=False))
    (OUT / "session_conditional_gate.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
