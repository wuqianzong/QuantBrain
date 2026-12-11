# Which confirmation identifies DI-blocked signals that become trends?

Date: 2026-12-07. Status: research screen, negative result.

## Decision

**No reliable confirmation was found.** Neither a subsequent trigger nor a
static condition at the blocked signal separates the blocked entries that
become big trends from those that do not, once volatility normalisation and
out-of-sample stability are accounted for.

- Every dynamic confirmation tested fires in 96-100% of cases and has a lift
  of 0.98-1.02 over the unconditional +3R rate. They cannot discriminate.
- The strongest static effect — "low volatility is better" — is a
  normalisation artefact: the outcome is measured in R = 1.5 x ATR, so
  conditioning on ATR conditions on the denominator. With a fixed R the
  effect largely disappears (P1) or reverses (P2).
- Two conditions survived the fixed-R check in the pooled sample: P1 session
  (Asia better than US) and P2 distance from the H4 EMA200. Both **fail the
  untouched window**, so neither is stable.

The "tag it and wait for confirmation" design therefore has no indicator to
wait for. Building it on the candidates above would fit period artefacts.

## 1. Setup

Blocked events are the first bar of each contiguous DI-blocked P1/P2 signal run
(543 P1, 818 P2). Outcome: +3R before -1R within 60 H4 bars in the signal
direction, R = 1.5 x H4 ATR. Base rates: **40.7% (P1)** and **33.5% (P2)**.

Because R scales with ATR, every screen is re-run with a fixed R (1.5 x the
sample median ATR) to remove the volatility normalisation confound.

## 2. Dynamic confirmations

First occurrence within 24 H4 bars; outcome measured from the confirmation bar.

| Cohort | Confirmation | Confirm rate | Confirmed +3R | Lift |
|---|---|---:|---:|---:|
| P1 | H4 EMA50 reclaim | 71.8% | 0.415 | 1.02 |
| P1 | DI flip | 96.3% | 0.405 | 1.00 |
| P1 | Price breakout | 98.2% | 0.405 | 1.00 |
| P1 | M5 MACD cross | 100% | 0.409 | 1.00 |
| P1 | M5 RSI-50 reclaim | 100% | 0.407 | 1.00 |
| P2 | H4 EMA50 reclaim | 77.9% | 0.339 | 1.01 |
| P2 | DI flip | 96.9% | 0.335 | 1.00 |
| P2 | Price breakout | 99.1% | 0.329 | 0.98 |
| P2 | M5 MACD cross | 100% | 0.333 | 0.99 |
| P2 | M5 RSI-50 reclaim | 100% | 0.334 | 1.00 |

None of them adds information. The reason is mechanical: they are near-universal
within the window, so they select almost the whole cohort.

## 3. Static conditions and the volatility confound

R-based outcome, top vs bottom tercile:

| Cohort | Condition | Top tercile | Bottom tercile | Spread |
|---|---|---:|---:|---:|
| P1 | H4 ATR regime | 0.280 | 0.519 | -0.239 |
| P1 | H4 DI spread | 0.486 | 0.348 | +0.138 |
| P1 | Distance from EMA200 | 0.429 | 0.414 | +0.015 |
| P2 | H4 ATR regime | 0.198 | 0.447 | -0.249 |
| P2 | Distance from EMA200 | 0.399 | 0.234 | +0.165 |
| P2 | M5 MACD histogram | 0.410 | 0.300 | +0.110 |

Fixed-R re-check:

| Cohort | Condition | Low | High | Spread | z |
|---|---|---:|---:|---:|---:|
| P1 | H4 ATR regime | 0.453 | 0.385 | +0.068 | — |
| P2 | H4 ATR regime | 0.341 | 0.392 | -0.051 | — |
| P1 | H4 DI spread | 0.387 | 0.475 | +0.088 | 1.70 |
| P2 | Distance from EMA200 | 0.289 | 0.451 | +0.161 | 3.90 |

The ATR-regime effect collapses or reverses with fixed R: it was the
denominator, not information. The DI-spread (P1) and EMA200-distance (P2)
effects survive the re-check, but weakly to moderately.

## 4. Out-of-sample stability

+3R rate by window, fixed condition:

| Cohort / condition | Discovery 2015-2021 | Validation 2021-2024 | Untouched 2024-2026 |
|---|---:|---:|---:|
| P2 EMA200 distance, low | 0.225 | 0.231 | 0.328 |
| P2 EMA200 distance, high | 0.380 | 0.530 | **0.284** |
| P1 Asia | 0.561 | 0.491 | **0.268** |
| P1 US | 0.271 | 0.382 | 0.273 |

Both patterns are strong in discovery and validation and then break in the
untouched window. The P2 EMA200 edge reverses; the P1 Asia edge falls below
the US. These are regime effects, not stable discriminator.

## 5. What this means

The blocked cohort is not separable with the price and indicator data tested.
That is consistent with the earlier findings:

- the blocked cohort's forward drift is small and regime-dependent;
- the DI gate itself flips sign almost daily and its edge has decayed;
- the entry timing clause, not DI, explains most missed trends.

A watchlist that waits for a confirmation is therefore not supported. The
confirmations are too common, and the static conditions that look useful are
period artefacts.

## 6. What could still be tested

If the idea is pursued, the next inputs must be **selective** (firing in
20-70% of cases, so they can discriminate) and **not derived from the same
price series** in the same way:

1. A retest-and-hold pattern: price returns to the blocked signal level and
   closes in the signal direction within a few bars (selective by
   construction).
2. A volatility-contraction-then-expansion pattern (squeeze then break).
3. A second same-direction signal after a pullback, rather than the first
   blocked one.
4. Exogenous information: positioning, order flow, cross-asset or volatility
   term structure — not another moving average on the same candles.

Any candidate must pass the same sequence: fixed-R confound check, then
stability across discovery, validation and untouched.

## Reproduction

```
python3 -m research.oanda_rule_based.blocked_confirmation_screen
python3 -m research.oanda_rule_based.blocked_confirmation_study
python3 -m research.oanda_rule_based.blocked_watchlist_sim
```

Artifacts: `artifacts/oanda_rule_based/blocked_watchlist/`
(`screen_detail.csv.gz`, `static_screen.csv`, `dynamic_screen.csv`,
`watchlist_detail.csv.gz`, `watchlist_sim.json`).

## 7. Selective confirmations tested (2026-12-07)

The first screen's dynamic confirmations were near-universal. This round tested
three selective candidates:

| Cohort | Confirmation | n | Confirm rate | +3R | Lift |
|---|---|---:|---:|---:|---:|
| P1 | retest and hold | 531 | 97.8% | 0.405 | 0.99 |
| P1 | squeeze then break | 240 | 44.2% | 0.404 | 0.99 |
| P1 | SPX 500 trend agrees | 341 | 62.8% | 0.408 | 1.00 |
| P1 | Euro Stoxx 50 agrees | 343 | 63.2% | 0.426 | 1.05 |
| P2 | retest and hold | 802 | 98.0% | 0.330 | 0.99 |
| P2 | squeeze then break | 328 | 40.1% | 0.284 | 0.85 |
| P2 | SPX 500 trend agrees | 314 | 38.4% | 0.293 | 0.87 |
| P2 | Euro Stoxx 50 agrees | 357 | 43.6% | 0.308 | 0.92 |

Base +3R: 40.7% (P1), 33.5% (P2). Retest is selective only in theory (it fires
98% of the time). Squeeze and cross-asset are genuinely selective and are
neutral (P1) or worse (P2). None helps.

### Positioning

OANDA client position book, hourly, from 2017-06. In-sample terciles looked
promising: P1 low long-share 48.6% vs high 37.7%; P2 high long-share 33.0% vs
low 27.9%; P2 low underwater 37.5% vs high 27.4%.

Re-running with a **causal** classification (rolling 180-day terciles of the
hourly long-share, compared at the event time) removes most of it:

| Cohort | Window | High long-share | Mid | Low |
|---|---|---:|---:|---:|
| P2 | 2017-2021 | 0.398 (n=123) | 0.324 (n=74) | 0.315 (n=54) |
| P2 | 2021-2024 | 0.390 (n=82) | 0.279 (n=43) | 0.314 (n=70) |
| P2 | 2024-2026 | 0.314 (n=153) | 0.135 (n=37) | 0.444 (n=9) |
| P1 | 2017-2021 | 0.387 (n=75) | 0.558 (n=43) | 0.300 (n=20) |
| P1 | 2021-2024 | 0.388 (n=67) | 0.542 (n=24) | 0.385 (n=104) |

For P2 shorts, high retail long-share is consistently better by about 3-5
percentage points over the window base — a contrarian tilt, but small. For P1
the causal split shows no actionable pattern: the mid bucket is best, and it is
too small and unstable to trade.

**Conclusion:** the retest, squeeze, cross-asset and causal positioning tests
all fail to produce a reliable confirmation. The only residual is a small P2
contrarian positioning tilt, which is not strong enough to stand alone.
