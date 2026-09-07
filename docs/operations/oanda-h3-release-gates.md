# OANDA H3 Portfolio Release Gates

> Indicator-lineage update (2026-09-07): the detailed historical figures below
> were produced before Python adopted MetaTrader's standard `iATR` formula.
> The separate aligned rerun is under `artifacts/oanda_profile5_h3_mt5_aligned/`.
> Its fixed baseline PF is 0.974; the one-position moderate-cost recent RSI
> runner PF is 1.104 and current-rate financing-stress PF is 1.089. However,
> financing-stressed development PF is 0.982 and the annual-bootstrap interval
> crosses zero. Treat all earlier promotion gates as stale until the full gate
> suite is regenerated.

## Candidate being evaluated

This gate applies only to the frozen OANDA-native EUR/USD plus USD/JPY
portfolio:

- fresh Bollinger 20/2 close breakout on a completed H3 bid candle;
- entry at the next H3 executable open;
- protective stop at 1.5 entry-time H3 ATR;
- no take-profit and no holding-time cap;
- at each newly reached +0.5 ATR executable-close rung, exit when the latest 30
  completed M15 direction-aligned RSI(14) observations reject mean RSI at least
  60 using the nominal 5% Student-t/HAC rule;
- maximum one open position per instrument and no post-exit cooldown.

The entry is currently deterministic. Earlier OANDA models did not demonstrate
enough out-of-sample predictive power to gate this H3 candidate. A model must
not be reintroduced without a new purged walk-forward test against this exact
uncapped economic outcome.

## Current classification

**RESEARCH REJECTED — SHADOW OBSERVATION ONLY — NOT PRACTICE-ORDER READY**

Order submission remains disabled. Shadow-ready means the historical candidate
has enough evidence to justify production-equivalent observation; it is not a
claim of future profitability.

## Historical gates

| Gate | Requirement | Current evidence | Status |
|---|---|---|---|
| Costs | Historical bid/ask plus side-specific financing stress and 0.10 pip slippage per side | Included for both instruments | Pass with limitation |
| Preregistered broad replication | Frozen rule on GBP/USD, AUD/USD, NZD/USD, USD/CAD, and USD/CHF | 0/5 pass; combined PF 0.908 full and 0.885 recent | **Fail** |
| Trade count | At least 1,500 resolved combined trades | 1,905 | Pass |
| Aggregate PF | At least 1.10 full and 1.15 recent | 1.127 full; 1.196 recent | Pass |
| Annual mean | Year-block bootstrap 95% interval above zero | +2.7 to +32.4 ATR/year | Pass |
| Regime breadth | At least 9 of 12 years positive | 10 of 12 | Pass |
| Selected second instrument | Frozen rule positive on USD/JPY | USD/JPY PF 1.134 after current-rate stress | Pass, but selection-sensitive |
| Portfolio risk | Synchronized M15 drawdown below 10% at 0.25% stop risk per instrument | 8.01% | Pass |
| Intrabar portfolio risk | Tick or finer-than-M15 combined adverse excursion | Not available | Limitation |
| Untouched future sample | Production-equivalent observations after rule freeze | None yet | Pending |

The historical gates are deliberately portfolio-level. EUR/USD and USD/JPY
each have weak regimes; neither should be described as uniformly profitable.
The subsequently preregistered five-major panel failed decisively, so the
EUR/USD plus USD/JPY portfolio must be treated as a selected market-specific
hypothesis rather than evidence of a general FX edge. The orderless forward
collector remains useful, but broad deployment is blocked.

An instrument-blind pooled logistic entry gate was also rejected. It selected
PF 1.051 on 2019-2020 but fell to PF 0.846 and -211.1 ATR over 1,577 trades in
2021-2026. The existing historical markets are exhausted for entry-filter
selection; repeated tuning on them is prohibited.

The preregistered untouched 2005-2014 reverse-time holdout also failed: 1,851
combined trades produced PF 0.936 and -105.2 ATR after the frozen cost stress;
EUR/USD PF was 0.964, USD/JPY PF was 0.909, and only 3 of 10 years were
positive. This rejects the current strategy for production development. The
collector may continue only as orderless research observation, and its report
hard-blocks practice eligibility regardless of operational metrics.

## Shadow gate

Run with no order creation or position mutation. Promotion to practice orders
requires all of the following:

1. At least six calendar months and 75 resolved shadow trades across the two
   instruments, whichever takes longer.
   Calendar time accrues only between successful collector cycles. A gap over
   15 minutes resets the six-month clock, and a stale collector cannot pass.
   Trades, checkpoints, P&L, and drawdown from before that reset are excluded
   from the new uninterrupted forward window.
2. Every entry candidate, skipped overlapping candidate, checkpoint, stop, and
   RSI exit is persisted and reproducible from retained OANDA candles.
3. Research and production exit decisions agree for 100% of observed
   checkpoints. Each checkpoint retains the raw 30-value RSI window and is
   independently replayed by the release report.
4. Shadow net P&L after observed spread, current financing, and modeled
   slippage is positive with PF at least 1.05.
5. Shadow mark-to-market drawdown at 0.25% simulated risk per instrument stays
   below 12%. Marks use executable bid for longs and ask for shorts and include
   captured financing plus modeled slippage.
6. No unresolved duplicate-entry, stale-candle, state-recovery, unit-conversion,
   or missing-stop defect.
7. Current OANDA financing and margin metadata are refreshed and recorded
   without credentials before review.
8. The current state digest matches the head of the append-only chained audit
   journal, every journal link verifies, and the qualifying forward window
   begins no earlier than the first audited state.
9. A research review explicitly addresses the failed preregistered replication
   panel. A six-month operational pass alone cannot override that failure or
   authorize live capital.

Failure does not authorize threshold tuning on the shadow interval. Diagnose
the failure, define any changed rule in advance, assign a new strategy version,
and restart the forward gate.

## Practice-order gate

If the shadow gate passes, begin with the practice account only and at most
0.125% stop risk per instrument. Promotion beyond practice requires:

- at least three months and 50 resolved practice trades;
- broker transactions reconciled exactly with the shadow ledger;
- net performance after actual financing, spread, and slippage remains
  positive;
- no position ever lacks the broker-side protective stop;
- restart and network-failure drills recover without duplicate orders;
- an explicit reviewed release record.

The six-month/75-trade shadow threshold is an operational promotion gate, not
standalone statistical proof of profitability. Historical rolling-window
calibration shows that the positive-net/PF-1.05 rule passes only 55.1% of
representative 75-trade strategy windows, while a centered no-edge
approximation passes 41.6%. The outcome is therefore too noisy for a live-risk
decision but remains useful alongside perfect decision parity and clean
operations before starting very small practice orders.

Power calibration further shows that these counts are operational only. At
the selected historical mean of 0.110 ATR per trade and standard deviation of
2.601 ATR, estimated one-sided power is 10.0% at 75 trades and 13.0% at 150
trades. Approximately 3,482 independent trades would be required for 80%
power at 5%, before allowing for selection bias or changing regimes.

## Live gate

Live order submission requires a separate user decision after the practice
gate. It must never be enabled merely because a backtest, shadow run, or
practice run passes. Twelve continuous calendar months and 150 resolved
untouched trades are only a minimum operational history; they are not
statistically sufficient evidence of profitability. Standalone evidence at the
currently estimated effect requires approximately 3,500 independent untouched
trades. Any proposal to use fewer must supply a preregistered,
multiplicity-aware combination of independent evidence. No such route has
passed, and the failed pre-2015 holdout currently blocks all live review.

## Authoritative reports

- `artifacts/oanda_profile5_h3/reports/financing_calibration.json`
- `artifacts/oanda_profile5_h3/reports/financing_stress.json`
- `artifacts/oanda_profile5_h3/reports/replication_panel.json`
- `artifacts/oanda_profile5_h3/reports/cross_market_failure_analysis.json`
- `artifacts/oanda_profile5_h3/reports/pooled_entry_gate.json`
- `artifacts/oanda_profile5_h3/reports/pre2015_holdout.json`
- `artifacts/oanda_profile5_h3_usdjpy/reports/frozen_uncapped_replication.json`
- `artifacts/oanda_profile5_h3/reports/two_instrument_portfolio.json`
- `artifacts/oanda_profile5_h3/reports/two_instrument_mtm.json`
- `artifacts/oanda_profile5_h3/reports/shadow_forward_report.json`
- `artifacts/oanda_profile5_h3/reports/forward_gate_calibration.json`

The historical reports are research evidence. The shadow ledger and forward
report become the authoritative evidence for the pending gate only while the
collector's continuous-coverage status is current.
