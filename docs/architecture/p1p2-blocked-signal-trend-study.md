# P1/P2 blocked signals: do they precede a big trend, and is it opposite?

Date: 2026-12-04. Status: research result, no production change.

## Decision

The premise does not hold well enough to trade.

- **Blocked signals do not precede an unusually large 48-hour move.** The
  predicted-direction excursion after a blocked signal is no larger than after
  a random bar, and in the blocked-P1 case it is slightly smaller.
- **There is a real but weak contrarian tilt for blocked P1.** The
  opposite-direction excursion is larger than random: 10.5% of blocked P1
  signals reach +3R against the signal versus 6.3% for a random bar, and the
  48-hour terminal move is -7.95 pips in the predicted direction (t = -2.45).
  That is a drift of roughly 0.18R, not a big trend.
- **Blocked P2 is not contrarian.** Its 48-hour move is mildly in the
  predicted direction. Fading it loses money (-0.150R per event pooled,
  t = -2.21).
- **The P1 tilt is not capturable.** Fading blocked P1 is +0.151R per event
  without a stop, but drops to +0.034R with a 1R stop, is negative in the
  untouched window, and falls to +0.046R (t = 0.39) on the non-overlapping
  subset. It is an artefact of clustered, overlapping signals.

## 1. Question

For EUR/USD entries that pass every rule except the H4 DI[-2] gate:

1. Do they precede a large move within 48 hours?
2. If so, is the move systematically opposite to the P1/P2 prediction, so a
   contrarian capture could be built?

## 2. Method

Event-level path study on the production signal cache (2015-04..2026-09).

For every DI-blocked entry decision, measured from the signal bar over the
next 48 hours (576 M5 bars):

- **MFE**: maximum favourable excursion in the predicted direction, in R.
- **MAE**: maximum adverse excursion, i.e. the opposite direction, in R.
- **Terminal return** in the predicted direction at 4h, 12h, 24h, 48h.

`R` is the decision's own structural stop distance (`|entry - stop|`), so P1
uses `max(1.5 x H4 ATR, 0.003)` and P2 uses `1.5 x H4 ATR`. The paths use
executable prices: a long is entered at the ask and marked on bid highs/lows;
a short is entered at the bid and marked on ask highs/lows.

Cohorts are de-duplicated to the first bar of each contiguous signal run.
Events are not de-overlapped in the main tables; a non-overlapping subset is
reported in section 6 because overlapping events inflate any drift estimate.

The unconditional comparison uses the *same* R definition, including P1's
0.003 floor. This matters: comparing against raw 1.5 x ATR would make blocked
P1 moves look artificially small.

## 3. Do blocked signals precede a big move?

48-hour path by cohort, R units:

| Cohort | n | MFE (pred) | MAE (opp) | MAE/MFE | Share with opp > pred |
|---|---:|---:|---:|---:|---:|
| P1 blocked | 543 | 1.25 | 1.44 | 1.15 | 0.516 |
| P1 admitted | 776 | 1.43 | 1.31 | 0.92 | 0.469 |
| P2 blocked | 822 | 1.34 | 1.32 | 0.98 | 0.471 |
| P2 admitted | 571 | 1.32 | 1.38 | 1.05 | 0.450 |

Reach probabilities:

| Cohort | pred >= 1R | pred >= 2R | pred >= 3R | opp >= 1R | opp >= 2R | opp >= 3R |
|---|---:|---:|---:|---:|---:|---:|
| P1 blocked | 0.499 | 0.227 | 0.055 | 0.582 | 0.223 | 0.105 |
| P1 admitted | 0.537 | 0.259 | 0.124 | 0.512 | 0.207 | 0.077 |
| P2 blocked | 0.516 | 0.219 | 0.071 | 0.485 | 0.196 | 0.083 |
| P2 admitted | 0.576 | 0.249 | 0.067 | 0.461 | 0.240 | 0.110 |

Unconditional 48-hour distribution, matched R definition, non-overlapping
sample (17,724 bars):

| R definition | Mean up | Mean down | up >= 2R | down >= 2R | up >= 3R | down >= 3R |
|---|---:|---:|---:|---:|---:|---:|
| P1 (floor 0.003) | 1.29 | 1.25 | 0.213 | 0.193 | 0.076 | 0.063 |
| P2 (no floor) | 1.32 | 1.29 | 0.219 | 0.204 | 0.082 | 0.069 |

Against that baseline:

- **Blocked P1**: the predicted-direction move is *weaker* than random
  (3R reach 0.055 vs 0.076), while the opposite-direction move is
  *stronger* (3R reach 0.105 vs 0.063, 1.67x). The signal is contrarian.
- **Blocked P2**: both directions are at or near the unconditional level
  (0.071 vs 0.082 predicted, 0.083 vs 0.069 opposite). No meaningful tilt.
- **Admitted P1** is the only cohort with a better predicted-direction tail
  than random (0.124 vs 0.076 at 3R). That is what the DI gate is selecting.

So the answer to "do blocked trades lead to a big trend in 48 hours" is **no**
in the predicted direction. For blocked P1 the *opposite* tail is elevated,
but the median behaviour is ordinary.

## 4. Terminal direction

Mean 48-hour terminal return in the predicted direction, pips:

| Cohort | 4h | 12h | 24h | 48h | 48h t |
|---|---:|---:|---:|---:|---:|
| P1 blocked | -2.84 | -3.73 | -2.29 | **-7.95** | **-2.45** |
| P1 admitted | -1.74 | +3.10 | +2.81 | +4.02 | 1.31 |
| P2 blocked | -2.58 | -0.64 | -0.27 | +2.01 | 0.74 |
| P2 admitted | -0.76 | -1.53 | +2.02 | +1.89 | 0.56 |

The P1 blocked counter-drift is the clearest directional result in the study:
about -8 pips over 48 hours, t = -2.45. At a typical R of roughly 40-45 pips
that is about 0.18R. It is statistically detectable and economically small.

The negative 4-hour entries across all four cohorts are the spread and the
short-horizon noise of the entry trigger, not a tradable pattern.

## 5. Where the P1 tilt lives

Blocked cohorts by entry session:

| Cohort | Session | n | MFE | MAE | MAE/MFE | 48h terminal | t |
|---|---|---:|---:|---:|---:|---:|---:|
| P1 blocked | ASIA | 196 | 1.40 | 1.43 | 1.02 | -4.20 | -0.76 |
| P1 blocked | EUROPE | 148 | 1.12 | 1.61 | 1.43 | -9.68 | -1.55 |
| P1 blocked | US | 171 | 1.12 | 1.36 | 1.21 | **-12.22** | **-2.21** |
| P1 blocked | OFF | 28 | 1.63 | 1.13 | 0.70 | +1.05 | 0.07 |
| P2 blocked | ASIA | 283 | 1.43 | 1.36 | 0.96 | +1.72 | 0.37 |
| P2 blocked | EUROPE | 214 | 1.41 | 1.44 | 1.03 | +3.23 | 0.57 |
| P2 blocked | US | 271 | 1.21 | 1.23 | 1.01 | +0.30 | 0.07 |
| P2 blocked | OFF | 54 | 1.31 | 1.08 | 0.82 | +7.23 | 0.86 |

The blocked-P1 counter-drift is concentrated in the US (-12.22 pips,
t = -2.21) and Europe (-9.68, t = -1.55). Asia shows essentially none
(-4.20, t = -0.76). Blocked P2 shows no tilt in any session.

## 6. Can it be captured?

Event-level fade: blocked P1 becomes a short, blocked P2 becomes a long,
held 48 hours, entered and exited at executable prices plus 0.1 pip slippage
per side. R is the original stop distance.

| Fade | Rule | Discovery | Validation | Untouched | Pooled | Non-overlapping |
|---|---|---:|---:|---:|---:|---:|
| P1 blocked | no stop | +0.151 (1.59) | +0.258 (2.00) | -0.047 (-0.34) | +0.151 (2.21) | +0.046 (0.39) |
| P1 blocked | 1R stop | +0.113 (1.47) | +0.032 (0.29) | -0.148 (-1.18) | +0.034 (0.58) | -0.053 (-0.56) |
| P2 blocked | no stop | -0.113 (-1.07) | -0.135 (-1.06) | -0.243 (-2.23) | -0.150 (-2.21) | -0.170 (-1.55) |
| P2 blocked | 1R stop | +0.020 (0.28) | -0.008 (-0.08) | -0.266 (-3.58) | -0.057 (-1.19) | -0.062 (-0.80) |

Stop-width sensitivity for the P1 fade (mean R per event):

| Events | Stop 1R | Stop 2R | Stop 3R | No stop |
|---|---:|---:|---:|---:|
| All 543 | +0.034 | -0.005 | +0.085 | +0.151 |
| Non-overlapping 175 | -0.053 | -0.113 | -0.028 | +0.046 |

Two things kill it:

1. **A protective stop removes the edge.** The counter-drift arrives after an
   adverse excursion that hits a 1-2R stop first. Only the unbounded hold
   keeps a positive mean, and that carry is not a strategy.
2. **The pooled no-stop result is overlap-inflated.** Compressing 543 events
   to 175 non-overlapping ones cuts the mean from +0.151R to +0.046R. The
   untouched window is negative regardless.

Blocked P2 is the mirror image: fading it is *negative* in every window, so
the blocked SELL was mildly directionally right. That is the opposite of the
hypothesis and rules out a blanket "reverse the blocked signal" rule.

## 7. Interpretation

The blocked cohorts are not trend precursors. Their 48-hour excursion
distribution is close to the unconditional distribution; what the DI gate
blocks is mostly ordinary noise, not suppressed large moves.

The one genuine pattern is a weak contrarian drift in blocked P1: a BUY
signal that appears while the H4 DI says downtrend is followed by roughly
-8 pips over 48 hours, and its opposite 3R tail is 1.7x more likely than
random. This is consistent with the blocked P1 signal marking trend
exhaustion rather than continuation. It is too small to cover a stop, and it
is absent in Asia and in blocked P2.

The practical reading is close to the earlier cross-pair and session
conclusions: the entry signal's value is not in predicting direction at a
tradeable horizon. The DI-blocked cohort is not a hidden trend reservoir.

## 8. Caveats

- Events overlap in their 48-hour windows. The pooled estimate is
  overlap-inflated; the non-overlapping subset is the honest number.
- The event-level test assumes independent trades and ignores the
  one-position-at-a-time constraint, financing, and stop gaps.
- A fixed 48-hour exit is not the production exit engine. The production
  engine's stops and targets change the outcome, which is why the earlier
  `blocked_all` replay showed roughly -0.025R per trade pooled.
- Four cohorts x four horizons x three sessions is a large comparison
  surface. The P1 48-hour result is the only one with |t| above 2, and it is
  not robust to the non-overlapping subset.
- Blocked P2 held 48 hours in its *own* direction is mildly positive in every
  window (+0.11 to +0.24R), which is a separate observation. It is not
  pursued here because it contradicts the production gate's intent and has
  not been tested with a bounded risk profile.

## 9. Are blocked signals suitable for mean reversion?

The signal locations look like mean-reversion setups. At the signal bar:

| Cohort | n | Distance from M5 SMA25 (ATR) | RSI | Share beyond 1.5 ATR |
|---|---:|---:|---:|---:|
| P1 blocked | 543 | +2.32 | 65.4 | 0.81 |
| P1 admitted | 776 | +2.48 | 66.5 | 0.84 |
| P2 blocked | 822 | -2.29 | 35.0 | 0.81 |
| P2 admitted | 571 | -2.31 | 35.3 | 0.80 |

So blocked P1 fires on an overbought extension above the short mean, and
blocked P2 on an oversold extension below it. That is exactly where a
mean-reversion entry would fade.

A proper MR design was tested on that cohort:

- blocked P1 -> sell, target the M5 SMA25, stop `k` M5 ATR above entry;
- blocked P2 -> buy, target the M5 SMA25, stop `k` M5 ATR below entry;
- time exit 12h or 24h; stop assumed first when a bar contains both levels.

Blocked P1, mean R per trade:

| k (M5 ATR) | Discovery | Validation | Untouched | Pooled | Pooled t | Target hit | Stop hit |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1.0 | -0.451 | -0.318 | -0.448 | **-0.403** | **-7.13** | 0.188 | 0.810 |
| 2.0 | -0.360 | -0.140 | -0.272 | **-0.264** | **-5.89** | 0.345 | 0.644 |
| 3.0 | -0.258 | -0.148 | -0.172 | **-0.202** | **-5.27** | 0.445 | 0.531 |

Blocked P2 is worse still: -0.425R at k=1 (t = -10.20), and negative for every
k and window. The same rule applied to *any* stretched bar, without the
blocked-signal condition, loses even more (-0.15R to -0.59R per trade on
32,000 events), so the problem is the MR geometry, not the signal.

The geometry is the whole story. The mean is only about 2.3 M5 ATR away while
the stop is 1-3 ATR away. For k=1 the target is reached 18.8% of the time and
the stop 81.0%; breakeven needs about 30%. For k=3 the target is reached 44.5%
of the time and the stop 53.1%; breakeven needs about 57%. No k is close.

The fixed 48-hour fade in section 6 looked better only because it had no stop
and rode through the adverse excursion. That is not a mean-reversion trade and
it does not survive de-overlapping.

**Conclusion: no.** Blocked signals sit at mean-reversion locations, but price
does not revert to the mean reliably enough to clear the stop before the
target. The setup looks right and the path does not cooperate.

## 10. Recommendation

1. Do not build a contrarian capture on blocked signals. The only positive
   variant needs an unbounded hold and does not survive de-overlapping.
2. Do not reverse blocked signals as a rule. The P1 fade and the P2 fade have
   opposite signs.
3. If this thread is pursued, the defensible question is why blocked P2 held
   48 hours is mildly positive in all three windows despite the production
   exit engine turning it into noise. That is an exit-management question,
   not an entry-direction question.

## Reproduction

```
python3 -m research.oanda_rule_based.blocked_trend_study
python3 -m research.oanda_rule_based.blocked_capture_test
python3 -m research.oanda_rule_based.blocked_meanrev_test
```

Artifacts: `artifacts/oanda_rule_based/blocked_trend/`
(`cohorts.csv`, `sessions.csv`, `unconditional.json`,
`capture_event_level.csv`, `capture_nonoverlap.csv`, `meanrev_test.csv`).
