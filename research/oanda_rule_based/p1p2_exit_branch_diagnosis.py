"""Which exit branch cuts real trends short on the rejected pairs, and how do
the account-currency profit milestones translate into R on each pair?

Discovery 2015-2020 ledgers. A "real trend" trade is one whose price path
reached +2R before -1R (entry_lab barrier), independent of the exit.

Prints, per profile:
  - median initial risk in USD at 1,000 units and the implied R value of the
    exit family's fixed milestones (activation 3, standard 4, high 10,
    runner 15 account-currency units at threshold scale 1.0)
  - for real-trend trades: exit-reason mix, median holding hours, median
    peak R reached, median realized R
Run: python -m research.oanda_rule_based.p1p2_exit_branch_diagnosis
"""
from __future__ import annotations

import math

import pandas as pd

from research.oanda_rule_based.entry_lab import HORIZON, OUT, STOP_ATR, TARGET_R, WINDOWS, _barrier, load_pairs

PROFILES = [("EUR_USD", 1), ("EUR_USD", 2), ("USD_JPY", 1), ("AUD_JPY", 1), ("AUD_USD", 1),
            ("USD_CHF", 1), ("GBP_USD", 2), ("USD_CAD", 2)]


def _branch(reason: str) -> str:
    r = str(reason).replace("protective_stop:", "")
    if r in ("Momentum ATR S1", "Mmt1"):
        return "momentum_S1"
    if r in ("Momentum ATR S2", "Mmt2"):
        return "momentum_S2"
    if r in ("Init", "Initialize ATR S1", "initial"):
        return "init"
    if r in ("Else ATR S1", "Exit"):
        return "exit_like"
    if r in ("Else ATR S2", "Unct"):
        return "uncertain"
    if r == "take_profit":
        return "take_profit"
    return "named_trigger"


def main() -> None:
    start, end = WINDOWS["discovery"]
    pairs = load_pairs()
    summary, mix = [], []
    for name, profile in PROFILES:
        p = pairs[name]
        d = 1 if profile == 1 else -1
        atr_v = p.f.atr.to_numpy()
        last_ok = int(p.index.searchsorted(end, side="left")) - HORIZON - 1
        led = p.ledger[(p.ledger.profile == profile) & (p.ledger.entry_time >= start) & (p.ledger.entry_time < end)].copy()
        real = []
        for e in led.itertuples():
            k = int(p.index.searchsorted(e.entry_time, side="right")) - 1
            ok = k >= 1 and k - 1 <= last_ok and math.isfinite(atr_v[k - 1])
            raw = _barrier(p.high, p.low, p.close, k + 1, float(e.entry_price), STOP_ATR * atr_v[k - 1], d)[0] if ok else float("nan")
            real.append(raw >= TARGET_R)
        led["real"] = real
        led["branch"] = led.exit_reason.map(_branch)
        risk = led.initial_risk_usd.median()
        rt = led[led.real]
        summary.append(dict(pair=name, profile=profile, median_risk_usd=round(risk, 2),
                            activation_3_in_R=round(3 / risk, 2), standard_4_in_R=round(4 / risk, 2),
                            high_10_in_R=round(10 / risk, 2), runner_15_in_R=round(15 / risk, 2),
                            real_n=len(rt), real_hold_h=round(rt.holding_hours.median(), 1),
                            real_peak_r=round(rt.max_profit_r.median(), 2), real_realized_r=round(rt.net_r.median(), 2)))
        m = rt.branch.value_counts(normalize=True).round(2).to_dict()
        mix.append(dict(pair=name, profile=profile, **m))
    s = pd.DataFrame(summary)
    x = pd.DataFrame(mix).fillna(0.0)
    s.to_csv(OUT / "exit_branch_diagnosis_summary.csv", index=False)
    x.to_csv(OUT / "exit_branch_diagnosis_mix.csv", index=False)
    pd.set_option("display.width", 250)
    print(s.to_string(index=False))
    print("\nexit branch that closed real-trend trades (share):")
    print(x.to_string(index=False))


if __name__ == "__main__":
    main()
