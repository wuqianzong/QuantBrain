"""Does a recent H4 W bottom / M top improve P1/P2 trades? (pre-registered 2026-10-01)

Ledgers: production P1/P2 10/21/7 trades from macd_parameter_study
(EUR/USD 442, USD/JPY 311, 2015-2026).

Patterns: H4 mid bars from the fx_lab cache. Loose detector (1.0 ATR pivots,
lows within 0.75 ATR, 3-40 bars apart, neckline break within 30 bars) and the
eye subset (Rule A: >= 7 bars apart, within 0.25 ATR, break within 7 bars of
the second low). A pattern counts for a trade when its neckline-break bar
CLOSED within the WINDOW H4 bars before entry (causal).

Each trade gets a context: "with" (W before a P1 BUY, M before a P2 SELL),
"against" (the opposite pattern), "both" or "none". The primary window is 12
H4 bars; 6 is reported.

Uses tested:
  veto          skip trades whose context is "against" (or "both")
  confirmation  mean R of "with" trades versus the rest (information; a sizing
                rule would follow only if this is large and stable)

Decision (same protocol as the other P1/P2 studies): discovery = entries before
2019-01-01, validation = after. The veto is a candidate if it raises total net
R on BOTH pairs in discovery, and it passes if it does so again on BOTH pairs
in validation. Ledger-level only: trades that a veto would free the slot for
are not modelled; a pass would require a full replay.

Run: python -m research.oanda_rule_based.p1p2_wm_context_study
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.fx_lab.data import bars  # noqa: E402
from research.fx_lab.engine import atr  # noqa: E402
from research.fx_lab.wm_eye_study import LOOSE, is_eye  # noqa: E402
from research.fx_lab.wm_shape_study import TF_SPEC, confirmed_pivots, pattern_signals  # noqa: E402
from research.oanda_rule_based.macd_parameter_study import ledger_path  # noqa: E402

OUT = ROOT / "artifacts" / "p1p2_wm_context"
SPLIT = pd.Timestamp("2019-01-01", tz="UTC")
WINDOWS = (12, 6)


def pattern_events(pair: str) -> pd.DataFrame:
    df = bars(pair, "H4")
    av = atr(df, 14).bfill().to_numpy(float)
    signals = pattern_signals(df, confirmed_pivots(df, 1.0), tolerance=0.75,
                              confirm_wait=TF_SPEC["H4"]["confirm_wait"], **LOOSE["H4"])
    return pd.DataFrame({"known": [df.index[s.signal_i] + pd.Timedelta(hours=4) for s in signals],
                         "kind": ["W" if s.side > 0 else "M" for s in signals],
                         "eye": [is_eye(df, s, av) for s in signals]})


def context(trades: pd.DataFrame, events: pd.DataFrame, window: int, eye_only: bool) -> pd.Series:
    ev = events[events.eye] if eye_only else events
    out = []
    for row in trades.itertuples():
        recent = ev[(ev.known <= row.entry_time) & (ev.known > row.entry_time - pd.Timedelta(hours=4 * window))]
        want = "W" if row.side == "BUY" else "M"
        has_with, has_against = (recent.kind == want).any(), (recent.kind != want).any()
        out.append("both" if has_with and has_against else "with" if has_with else "against" if has_against else "none")
    return pd.Series(out, index=trades.index)


def describe(r: pd.Series) -> str:
    if len(r) == 0:
        return "n=0"
    t = r.mean() / r.std(ddof=1) * math.sqrt(len(r)) if len(r) > 2 and r.std(ddof=1) > 0 else 0.0
    return f"{r.mean():+.3f} (n {len(r)}, sum {r.sum():+.1f}, t {t:+.1f})"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    report, verdict = {}, {}
    for pair in ("EUR_USD", "USD_JPY"):
        trades = pd.read_csv(ledger_path(pair, (10, 21, 7)))
        trades["entry_time"] = pd.to_datetime(trades.entry_time, utc=True)
        trades["period"] = np.where(trades.entry_time < SPLIT, "discovery", "validation")
        events = pattern_events(pair)
        for window in WINDOWS:
            for eye_only in (False, True):
                key = f"{pair} window {window} {'eye' if eye_only else 'loose'}"
                trades["ctx"] = context(trades, events, window, eye_only)
                entry = {}
                for period in ("discovery", "validation"):
                    part = trades[trades.period == period]
                    entry[period] = {ctx: describe(part[part.ctx == ctx].net_r) for ctx in ("with", "against", "both", "none")}
                    entry[period]["veto_gain_r"] = round(float(-part[part.ctx.isin(["against", "both"])].net_r.sum()), 2)
                report[key] = entry
                trades[["entry_time", "side", "net_r", "ctx"]].to_csv(OUT / f"{key.replace(' ', '_')}.csv", index=False)
    for window in WINDOWS:
        for label in ("loose", "eye"):
            gains = {pair: {p: report[f"{pair} window {window} {label}"][p]["veto_gain_r"] for p in ("discovery", "validation")}
                     for pair in ("EUR_USD", "USD_JPY")}
            candidate = all(g["discovery"] > 0 for g in gains.values())
            verdict[f"veto window {window} {label}"] = {"gains": gains, "candidate": candidate,
                                                        "pass": candidate and all(g["validation"] > 0 for g in gains.values()),
                                                        "primary": window == 12}
    (OUT / "report.json").write_text(json.dumps({"report": report, "verdict": verdict}, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    print(json.dumps(verdict, indent=1))


if __name__ == "__main__":
    main()
