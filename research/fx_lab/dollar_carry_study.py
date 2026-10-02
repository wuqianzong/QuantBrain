"""Dollar carry (Lustig, Roussanov & Verdelhan 2014, JFE), at OANDA retail costs.

Pre-registered before any run (2026-10-01).
* Basket: EUR, GBP, AUD, NZD, CAD, CHF, JPY against the USD, equal notional
  (1/7 each), from the 28-pair OANDA D1 universe download (2004-2026).
* Signal at each month-end close: the average policy-rate differential
  (foreign minus USD, research/fx_lab/rates.py). Long the foreign basket
  (short USD) when it is positive, short the basket when it is negative. It is
  held for the next month. The paper uses one-month forward discounts; policy
  rates are the available proxy.
* P&L: daily spot return plus financing, w x (i_foreign - i_usd) minus |w| x
  0.8%/yr markup, minus half the D1-close spread on each weight change (the
  conservative cost model of research/fx_lab/round3.py).
* Periods: 2005-2014 and 2015-2026. Pass: net Sharpe > 0 in both periods and
  full-period net Sharpe t > 2.
* Reported for context: always short USD, always long USD, and the carry-only
  component (financing).

Run: python -m research.fx_lab.dollar_carry_study
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from research.fx_lab.flow_effects_study import OUT
from research.fx_lab.rates import rate_series
from research.fx_lab.round3 import load_universe

PAIRS = ("EUR_USD", "GBP_USD", "AUD_USD", "NZD_USD", "USD_CAD", "USD_CHF", "USD_JPY")
MARKUP = 0.008
PERIODS = {"2005-2014": ("2005-01-01", "2015-01-01"), "2015-2026": ("2015-01-01", "2026-09-05"),
           "all": ("2005-01-01", "2026-09-05")}


def stats(daily: pd.Series) -> dict:
    years = len(daily) / 252
    ann, vol = daily.mean() * 252, daily.std() * math.sqrt(252)
    sharpe = ann / vol if vol > 0 else 0.0
    equity = daily.cumsum()
    return {"ann_return_pct": round(ann * 100, 2), "ann_vol_pct": round(vol * 100, 2), "sharpe": round(sharpe, 2),
            "t": round(sharpe * math.sqrt(years), 2), "max_dd_pct": round(float((equity.cummax() - equity).max()) * 100, 2),
            "positive_years": f"{int((daily.groupby(daily.index.year).sum() > 0).sum())}/{daily.index.year.nunique()}"}


def run(position: pd.Series, M: pd.DataFrame, S: pd.DataFrame, rates: pd.DataFrame) -> pd.DataFrame:
    """``position`` is +1 long foreign basket / -1 short, per day (already lagged)."""
    ret = M[list(PAIRS)].pct_change().fillna(0.0)
    parts = {}
    for pair in PAIRS:
        ccy = pair.replace("USD", "").strip("_")
        sign = 1.0 if pair.endswith("_USD") else -1.0  # long foreign = long XXX/USD or short USD/XXX
        w = position * sign / len(PAIRS)
        diff = (rates[ccy] - rates["USD"]) / 100.0
        carry = w * sign * diff / 252 - w.abs() * MARKUP / 252  # foreign-minus-USD rate on the foreign-long exposure
        cost = w.diff().abs().fillna(w.abs()) * S[pair] / 2
        parts[pair] = w * ret[pair] + carry - cost
        parts[pair + "_carry"] = carry
    frame = pd.DataFrame(parts)
    return pd.DataFrame({"net": frame[list(PAIRS)].sum(axis=1),
                         "carry": frame[[p + "_carry" for p in PAIRS]].sum(axis=1)})


def main() -> None:
    M, S = load_universe()
    M = M[M.index >= "2004-12-01"]
    S = S.reindex(M.index)
    rates = rate_series(pd.DatetimeIndex(M.index)).reindex(M.index).ffill()
    foreign = [p.replace("USD", "").strip("_") for p in PAIRS]
    avg_diff = rates[foreign].mean(axis=1) - rates["USD"]
    month_end = pd.Series(M.index, index=M.index).groupby([M.index.year, M.index.month]).transform("max") == M.index
    signal = np.sign(avg_diff).where(month_end).ffill().shift(1).fillna(0.0)
    variants = {"dollar carry": signal, "always short USD": pd.Series(1.0, index=M.index),
                "always long USD": pd.Series(-1.0, index=M.index)}
    report = {}
    for name, position in variants.items():
        result = run(position, M, S, rates)
        report[name] = {period: stats(result.net[(result.index >= s) & (result.index < e)]) for period, (s, e) in PERIODS.items()}
        report[name]["carry_component_ann_pct"] = round(float(result.carry.mean() * 252 * 100), 2)
    signal_share = signal[signal.index >= "2005-01-01"]
    report["dollar carry"]["share_of_days_short_usd"] = round(float((signal_share > 0).mean()), 3)
    d = report["dollar carry"]
    report["verdict"] = {"pass": bool(d["2005-2014"]["sharpe"] > 0 and d["2015-2026"]["sharpe"] > 0 and d["all"]["t"] > 2)}
    (OUT / "dollar_carry_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
