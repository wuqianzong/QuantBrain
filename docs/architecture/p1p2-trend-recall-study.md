# P1/P2 trend recall: can a second entry capture the missed 80%?

Date: 2026-12-04. Status: research result, no production change.

## Decision

The recall gap is real — P1/P2 catches about **22% of catchable +3R trends
within 48 hours**, matching the operator's 20% estimate. But the missed trends
are not a free pool of profit, and removing the entry filter does not capture
them.

Two findings decide it:

1. **Most misses are not the DI gate.** At a 48-hour window, 80% of missed
   trends are `no_signal` (the M5/M15 trigger or another gate never fired);
   only 20% are DI-blocked. Relaxing DI can recover at most ~15% of all trends,
   not the 80%.
2. **Removing the timing clause destroys profitability.** An H4-state entry
   that bypasses the M5/M15 trigger raises recall but loses money with the
   production exit engine: the DI-state version trades 1,278 times and loses
   -23.09R in discovery with a 56.65R drawdown; the close-vs-EMA200 version
   loses -22.42R. The repo's existing H4-spike entry family, which keeps the
   production timing but relaxes H4 gates, also produced no passing candidate.

The entry filter is doing real work. It is not merely limiting recall; it is
selecting the subset the exit engine can monetise. The 80% are mostly trends
the current exit engine cannot convert into profit, not trends it is unfairly
missing.

## 1. Recall measurement

Yardstick: from each H4 bar close, does price reach +3R before -1R within 60
H4 bars, with R = 1.5 x H4 ATR? Both directions, non-overlapping.

EUR/USD 2015-04..2026-09: **568 catchable +3R trends** (286 up, 282 down),
median duration 24 H4 bars (~4 trading days).

A trend is "captured" if a production P1 (up) or P2 (down) signal fires in the
same direction within K H4 bars of the trend start:

| Window | Captured | Missed: no signal | Missed: DI blocked |
|---|---:|---:|---:|
| K=6 (~24h) | 6.7% | 472 | 58 |
| **K=12 (~48h)** | **22.0%** | **356** | **87** |
| K=24 (~96h) | 37.3% | 269 | 87 |

At K=12 the miss composition is 80.4% `no_signal` and 19.6% `di_blocked`. By
direction, up trends are captured 23.8% of the time and down trends 20.2%.

This is the key diagnostic. The whole DI thread in this repository can address
at most the 87 DI-blocked trends — 15% of the total. The binding constraint is
the M5/M15 timing trigger and the other entry gates.

## 2. The obvious fix does not work

If the timing clause is the blocker, remove it: enter when the H4 trend state
flips, at the next M5 bar, with no M5/M15 trigger, and manage the position with
the production exit family (P1 exits for longs, P2 exits for shorts). Stop is
1.5 x H4 ATR; targets are the production profile distances.

| H4 state | Trades | Discovery | Validation | Untouched |
|---|---:|---:|---:|---:|
| DI sign | 1,278 | -23.09R | -3.06R | +8.49R |
| EMA50 vs EMA200 | 100 | +1.68R | +7.44R | +10.01R |
| Close vs EMA200 | 508 | -22.42R | -4.61R | -1.64R |

The two high-recall versions lose badly, with drawdowns of 56.65R and 35.49R in
discovery. Only the rare EMA50/EMA200 cross is positive, on 100 trades over 11
years — too few to matter, and its discovery profit factor is 0.95.

The repo's existing H4-spike entry family tested the same idea from a different
angle (H4 body >= k x ATR, then the production M5/M15 timing, with relaxed H4
gates). Its verdict file is empty (`"candidates": []`), and the per-variant
summary shows spike trades with mean R mostly negative and combined results
worse than production.

## 3. Why the exit engine cannot carry a weak entry

The earlier event study showed P1/P2 entries have near-zero directional forward
drift; the strategy's edge is in the exit engine's positive skew (35.5% win
rate, average win about 2.5x average loss). That skew depends on the entry
being momentum-confirmed: losers are cut early, winners are allowed to run.

A weak entry changes the composition of the trade population. Many more trades
start without momentum confirmation, so the stop is hit before the trend
develops, and the exit engine's asymmetry no longer produces a positive
expectancy. The exit engine is a good *manager*, not a universal profit engine.

## 4. What the 80% would actually require

A second entry must bring its own **quality filter** — not a relaxation of
P1/P2's filters. Three directions are defensible:

1. **Structural H4 entries** (EMA50/EMA200 cross) were the only positive
   variant. They are rare, but they are a genuinely different signal. A
   dedicated study with more pairs would raise the sample from 100 trades.
2. **Volatility breakout with momentum confirmation.** Entry on a range
   expansion that closes at the extreme, with a directional momentum filter.
   The repo's spike work tested a version of this and failed, but it kept the
   M5/M15 timing; a pure breakout variant with its own confirmation is
   different.
3. **A different asset class or timeframe.** Profile 8's evidence is that FX
   trend at OANDA costs is gross-negative, while the non-FX CFD universe is
   gross-positive. Adding another FX entry family fights the cost structure.

Each candidate should be screened with the existing `entry_lab` framework
(pooled across seven pairs, exit removed, +2R/-1R triple barrier) before any
full simulation, so that a positive result is not an artefact of one pair or
of the exit engine.

## 5. Recommendation

1. Do not pursue "remove the timing clause" as a route to the missing 80%. It
   is tested and it loses.
2. Do not expect the DI relaxation to recover more than ~15% of trends; the
   miss composition caps its value.
3. If a second entry is pursued, it must be a **new quality filter**, validated
   on the entry lab first, then combined with the exit engine and measured on
   displaced baseline trades — not just on its own P&L.
4. The honest base case: the current 22% recall may be close to what this exit
   engine can monetise. More recall without more quality is negative.

## Reproduction

```
python3 -m research.oanda_rule_based.trend_recall_study
python3 -m research.oanda_rule_based.trend_recall_second_entry
```

Artifacts: `artifacts/oanda_rule_based/trend_recall/`
(`recall_detail.csv`, `summary.json`, `state_di.csv.gz`,
`state_ema.csv.gz`, `state_close_ema.csv.gz`, `second_entry.json`).
