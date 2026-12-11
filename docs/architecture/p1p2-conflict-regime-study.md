# P1/P2 vs DI conflict: is there a contested-market regime to trade?

Date: 2026-12-04. Status: research result, no production change.

## Decision

**The fighting pattern exists in the indicator, not in the price. There is no
tradeable contested-market regime, so no strategy follows.**

The hypothesis was that P1/P2 finding a setup while H4 DI disagrees means two
forces are fighting and the market has not reached agreement. If true, the
path afterwards should be contested: low efficiency, frequent crossings of the
signal level, mean-reverting variance, and price contained in a band.

Measured over 5, 10, and 20 trading days, none of that is true:

- **Efficiency is identical.** 0.027 vs 0.030 at 5 days, 0.021 vs 0.020 at
  10 days, 0.013 vs 0.014 at 20 days (blocked vs unconditional).
- **Crossings are slightly *lower*, not higher.** 3.72/day vs 4.13 at 5 days
  (t = -3.20), 2.62 vs 2.91 at 10 days (t = -3.51). The blocked path is, if
  anything, less choppy than a random one.
- **Containment is slightly worse.** The share of bars within 1 ATR of the
  signal price is 0.358 vs 0.373 at 5 days, 0.261 vs 0.279 at 10 days.
- **Variance ratios and range/ATR are indistinguishable** from the
  unconditional sample at every horizon.
- **The one real effect is DI instability.** After a blocked signal the H4 DI
  flips sign 0.97 times per day versus 0.85 unconditionally (t = 5.64,
  p < 0.001). The effect survives at 20 days (0.91 vs 0.86), but the DI is
  already flipping almost daily, and it agrees with either side only about
  half the time over that horizon.

So the disagreement is a property of a noisy indicator, not a state the price
path respects. The natural range strategy was already tested directly: fade
the stretched extension, target the M5 SMA25, stop 1-3 ATR. It lost
-0.20R to -0.40R per trade with t between -5 and -7. There is no range to
trade.

## 1. What the hypothesis predicts

If two forces are fighting and agreement has not been reached, the price path
should show, relative to a normal market:

| Property | Contested regime predicts | Metric |
|---|---|---|
| Directional progress | low | efficiency ratio `\|net\| / path` |
| Oscillation around the level | high | crossings of the signal price per day |
| Mean reversion | strong (VR < 1) | variance ratio at 1h/1d/5d |
| Range containment | high | share of bars within 1 ATR of the signal |
| Volatility | high | 20-day range / ATR |

This is a path-character claim, not a directional one, so it is independent of
the earlier tests of whether blocked trades profit in either direction.

## 2. Method

Events are the first bar of each contiguous DI-blocked P1 or P2 signal run
(543 and 822 events respectively), plus the admitted cohorts and a sampled
unconditional baseline. For each event, the following 5-, 10-, and 20-day
windows are measured on M5 closes and highs/lows, with ATR taken from the H4
bar at the signal.

The unconditional baseline is sampled every 48 M5 bars (17,700 windows) and
uses the identical metric code.

The 48-hour restriction from the earlier study is removed: the shortest window
here is five trading days.

## 3. Path character, 5 days

| Cohort | n | Efficiency | Efficiency t | Crossings/day | Crossings t | Range/ATR | Contained 1 ATR | Contained t |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| P1 blocked | 543 | 0.027 | -2.36 | 3.72 | -3.20 | 6.67 | 0.358 | -1.65 |
| P1 admitted | 776 | 0.030 | 0.13 | 4.02 | -0.99 | 6.48 | 0.357 | -1.93 |
| P2 blocked | 822 | 0.029 | -0.77 | 4.17 | 0.29 | 6.40 | 0.378 | 0.63 |
| P2 admitted | 571 | 0.029 | -0.57 | 3.85 | -2.00 | 6.30 | 0.345 | -2.92 |
| Unconditional | 17,706 | 0.030 | — | 4.13 | — | 6.26 | 0.373 | — |

Variance ratios at 5 days: 0.936 / 0.911 / 0.915 / 0.898 / 0.912 (1h) and
0.686 / 0.682 / 0.689 / 0.636 / 0.674 (1d). All below 1, which is the normal
microstructure signature of 5-minute FX returns, not a conflict signal.

## 4. Path character, 10 and 20 days

| Horizon | Cohort | Efficiency | Efficiency t | Crossings/day | Crossings t | Contained 1 ATR |
|---|---|---:|---:|---:|---:|---:|
| 10d | P1 blocked | 0.021 | 0.57 | 2.62 | -3.51 | 0.261 |
| 10d | Unconditional | 0.020 | — | 2.91 | — | 0.279 |
| 20d | P1 blocked | 0.013 | -1.81 | 1.95 | -1.49 | 0.198 |
| 20d | Unconditional | 0.014 | — | 2.05 | — | 0.205 |

The pattern is stable across horizons: no efficiency loss, slightly fewer
crossings, slightly less containment. A contested market would show the
opposite on all three.

## 5. The one real effect: DI instability

Sign changes of the H4 DI sign per day over the window after the event:

| Cohort | 5-day flips/day | 20-day flips/day | DI agreement with its own side, 20d |
|---|---:|---:|---:|
| P1 blocked | 0.973 | 0.908 | 0.489 |
| P2 blocked | 0.967 | 0.903 | 0.518 |
| Unconditional | 0.854 | 0.855 | — |

The blocked cohorts see 6%-14% more DI flips, and the difference is strongly
significant (t = 5.2 to 6.7). So the *indicator* is less settled after a
disagreement.

But two facts make this untradeable as a regime:

1. The H4 DI flips sign almost once per day even unconditionally. It is not a
   persistent state variable, so "the DI is unstable" is the normal condition,
   not a special one.
2. Over 20 days the DI agrees with either side only 49%-52% of the time. It
   has no memory to exploit.

This also explains why the DI gate's measured edge was modest and has decayed
since 2021: it is a noisy gate, and disagreement is common.

## 6. Why no strategy follows

The candidate strategies that a contested regime would justify are ruled out
by the measurements:

- **Range fade** needs containment and low efficiency. Containment is slightly
  *lower* than random and efficiency is equal. The direct test (target the M5
  SMA25, stop 1-3 ATR) lost -0.20R to -0.40R per trade, t = -5 to -7.
- **Breakout failure** needs frequent failed breaks. Crossings of the signal
  level are *fewer* than random, not more.
- **Volatility expansion** needs a wider range. 20-day range/ATR is 13.37 vs
  12.53, a difference that does not survive normalisation by the same ATR and
  is not significant.
- **Trading the DI flip itself** has no state to hold: the indicator flips
  daily and is a coin flip over 20 days.

Building a strategy on a pattern that is not in the data would be curve
fitting. The honest output of the identification phase is a rejection of the
premise.

## 7. What would change this conclusion

The test above uses the disagreement between the fast P1/P2 setup and the H4
DI on the *same instrument*. A different definition of "two forces" could
still be tested:

- disagreement between EUR/USD's trend and a correlated pair's trend (the
  cross-pair data is already cached);
- disagreement between the M5 and H4 trend with the ADX strength as a weight,
  rather than the DI sign alone;
- a volatility-of-DI measure (how fast the DI is changing) as the conflict
  variable, rather than its sign.

Any of these would still have to pass the same path-character screen before a
strategy is worth designing.

## 8. Recommendation

1. Do not build a contested-regime strategy on P1/P2-vs-DI disagreement. The
   price path does not show the regime.
2. Keep the DI instability result as a diagnostic: the H4 DI is a noisy,
   nearly daily-flipping state variable, which is consistent with its decaying
   measured edge.
3. If the "two forces" idea is pursued, redefine the forces (cross-pair or
   DI-rate-of-change) and run the same identification screen first.

## Reproduction

```
python3 -m research.oanda_rule_based.blocked_fight_study
```

Artifacts: `artifacts/oanda_rule_based/fight/`
(`path_metrics.csv.gz`, `fight_summary.csv`, `summary.json`).
