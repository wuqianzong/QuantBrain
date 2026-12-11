# P1/P2 cross-pair confirmation: can a correlated pair substitute for the DI gate?

Date: 2026-12-03. Status: research result, no production change.

## Decision

**Rejected.** A correlated pair's P1/P2 signal is not a usable substitute for
EUR/USD's H4 DI[-2] gate, and it is not a usable additive entry trigger for the
trades that gate currently blocks.

The literal proposal — admit a DI-blocked EUR/USD entry when another pair
passed its own gate and fired P1/P2 in the matching direction — is
mechanically too rare. Across 2015-04 to 2021-01 it admits 2-12 trades in
total for the best lag settings, and the resulting P&L is noise. Widening the
confirmation window to a full H4 bar or a day does not rescue it.

The stronger version of the idea — substitute the correlated pair's own H4
DI[-2] state for EUR/USD's, which scales to the whole blocked cohort — is
also not an improvement. Replacing EUR/USD's DI with another pair's DI is
worse than baseline for every pair tested. Combining them with OR produces
small gains in two pairs that are **not** strongly correlated with EUR/USD,
and those gains reverse in the 2024-2026 window while simply dropping the DI
gate does better. That pattern is consistent with noise and period beta, not
with a cross-pair information channel.

A separate diagnostic in this study is worth keeping: the DI gate's value is
**not stable through time**. It is strongly positive in 2015-2020 and mildly
negative in 2021-2026 (section 6). That is a finding about the DI gate itself,
not evidence for cross-pair confirmation.

## 1. Question

The operator asked two things:

1. Find other pairs correlated with EUR/USD, and check whether P1/P2 works on
   them.
2. When P1/P2 fires on such a pair (call it pair B), can that serve as an
   entry signal for EUR/USD even when EUR/USD's DI[-2] gate blocks the trade?

The economic premise is that a correlated market independently corroborates
the USD/EUR direction, so its trend signal can replace EUR/USD's own
directional-index test.

## 2. Data and method

All signal candles are bid (`candle_price = B`), matching production. Fills
use the executable side of M5 bid/ask bars plus 0.1 pip per side. Production
`RuleBasedTrendEntries`, `UptrendExitFamily`, and `DowntrendExitFamily` are
used unchanged. Position size is a fixed 1,000 units.

| Pair | M5 history | Daily corr vs EUR/USD | M5 corr vs EUR/USD | Used for |
|---|---|---:|---:|---|
| USD/CHF | 2015-2026 | -0.779 | -0.696 | gate test |
| GBP/USD | 2015-2026 | +0.630 | +0.588 | gate test |
| AUD/USD | 2015-2026 | +0.548 | +0.535 | gate test |
| USD/CAD | 2015-2026 | -0.454 | -0.438 | gate test |
| USD/JPY | 2015-2026 | -0.450 | -0.397 | gate test |
| EUR/JPY | 2015-2026 | +0.406 | +0.462 | gate test |
| GBP/JPY | 2015-2026 | +0.154 | +0.173 | gate test |
| AUD/JPY | 2015-2026 | +0.132 | +0.178 | gate test |
| EUR/CAD | M15 only | +0.591 | n/a | correlation only |
| EUR/CHF | M15 only | +0.314 | n/a | correlation only |
| EUR/GBP | M15 only | +0.267 | n/a | correlation only |
| EUR/AUD | M15 only | +0.237 | n/a | correlation only |

The signal cache records, for every M5 bar, the production P1/P2 decision,
the same decision with the DI test removed, and the sign of H4 DI[-2]. Clone
functions reproduce the production engine exactly when the DI gate passes
(5,220 decision comparisons, 0 mismatches).

The direction map is frozen from the discovery-window correlation sign: a
negatively correlated pair's P1 confirms a EUR/USD short and vice versa.
Windows: discovery 2015-04-01..2021-01-01, validation 2021-01-01..2024-01-01,
untouched 2024-01-01..2026-09-04. Pair and lag selection is a discovery
decision only.

## 3. Correlated pairs are contemporaneous, not leading

If a correlated pair led EUR/USD, its signal could be predictive. It does not.
Cross-correlation of 5-minute log returns peaks at lag zero for every pair,
and every non-zero lag from -4h to +4h is below 0.01 in absolute value.

| Pair | r at lag 0 | best lag | max \|r\|, pair leads | max \|r\|, pair lags |
|---|---:|---:|---:|---:|
| USD/CHF | -0.696 | 0 | 0.004 | 0.006 |
| GBP/USD | +0.588 | 0 | 0.004 | 0.005 |
| AUD/USD | +0.535 | 0 | 0.003 | 0.004 |
| EUR/JPY | +0.462 | 0 | 0.005 | 0.004 |

Daily returns agree: the best lag is zero for every pair. A correlated pair
can therefore only corroborate EUR/USD **concurrently**. Its signal is not new
information arriving earlier; it is the same move observed in another market.

## 4. Does P1/P2 work on the correlated pairs?

No correlated pair currently has a validated standalone P1/P2 edge on the
full protocol. This is already recorded in the pair studies:

- GBP/USD, AUD/USD, USD/CHF, USD/CAD, AUD/JPY rejected.
- USD/JPY keeps P2 only, restricted to a bearish H4 regime below EMA200.
- EUR/JPY and GBP/JPY were never standalone-tested.

This matters for the premise. The proposal is conditioned on "P1/P2 works at
pair B", and among the pairs that are actually correlated with EUR/USD, none
passes that condition in the existing record.

The event study explains why a pair can be correlated and still be a poor
signal: pair-B entries carry almost no directional information about EUR/USD
at trading horizons.

| Pair | Signal | Events | 5m | 30m | 2h | 4h |
|---|---|---:|---:|---:|---:|---:|
| USD/CHF | P1 | 666 | -0.17 | -0.42 | -0.78 | -1.84 |
| USD/CHF | P2 | 572 | -0.04 | -0.63 | -1.59 | -2.17 |
| GBP/USD | P1 | 756 | +0.04 | +0.22 | +0.35 | +0.20 |
| GBP/USD | P2 | 607 | -0.14 | -0.37 | -0.04 | +0.12 |
| AUD/USD | P1 | 731 | +0.09 | +0.08 | +0.92 | +0.18 |
| AUD/USD | P2 | 679 | +0.01 | -0.33 | -0.74 | -1.16 |
| EUR/JPY | P2 | 568 | +0.17 | +0.61 | +1.07 | +1.61 |

Values are direction-adjusted EUR/USD forward returns in pips (positive means
the mapped direction was right). Almost all are within ±2 pips and most
t-statistics are below 2 in absolute value. The large 24-hour values in the
full table are trend drift, not timing information.

## 5. The literal proposal: event coincidence

Gate modes: `baseline` keeps the DI test; `blocked_all` trades only what DI
rejects; `blocked_xp` trades only DI-rejected entries that pair B confirms
within the last `lag` M5 bars. Discovery results:

| Pair | lag 0 | lag 1 | lag 3 | lag 12 | lag 48 | lag 96 |
|---|---:|---:|---:|---:|---:|---:|
| GBP/USD | +2.46R (9) | +2.23R (11) | +1.43R (12) | +0.10R (14) | +1.42R (15) | +0.14R (18) |
| USD/JPY | -1.40R (2) | +0.23R (3) | +0.23R (3) | n/a | n/a | n/a |
| EUR/JPY | -0.67R (7) | -2.44R (9) | -1.25R (10) | -3.28R (12) | -4.19R (17) | -1.80R (19) |
| USD/CHF | -0.88R (7) | -0.88R (7) | -0.81R (7) | -0.81R (7) | -1.48R (9) | -4.56R (14) |
| AUD/USD | -6.28R (8) | -6.28R (8) | -7.04R (9) | -7.97R (10) | -11.13R (18) | -13.98R (21) |
| USD/CAD | -6.23R (10) | -6.18R (12) | -6.18R (12) | n/a | n/a | n/a |
| GBP/JPY | -0.24R (2) | -1.05R (3) | -1.05R (3) | n/a | n/a | n/a |
| AUD/JPY | -3.02R (5) | -3.02R (5) | -3.02R (5) | n/a | n/a | n/a |

Parentheses are discovery trade counts. The entire 5.75-year discovery window
produces single-digit or low-double-digit trade counts, because two rare
events must coincide. Only GBP/USD is positive, by +2.46R on nine trades
(t = 0.40), and it gives back -4.09R in validation and -0.31R in the untouched
window.

The mechanical reason is visible directly: pair-B signals touch only
0.2%-2.9% of the EUR/USD signals that DI rejects.

| Pair | Blocked P1 confirmed | Blocked P2 confirmed |
|---|---:|---:|
| USD/CHF | 1.4% | 1.1% |
| GBP/USD | 2.3% | 1.5% |
| AUD/USD | 1.5% | 1.3% |
| EUR/JPY | 0.9% | 0.7% |

## 6. What the DI gate is actually blocking

This is the diagnostic that decides the question. In discovery, DI rejects
about as many opportunities as it admits, and the rejected cohort is clearly
negative:

| Discovery 2015-2021 | Trades | Net R | PF | Max DD | R/DD | Win |
|---|---:|---:|---:|---:|---:|---:|
| Baseline (DI admits) | 226 | +46.37 | 1.274 | 12.90R | 3.59 | 36.3% |
| No DI test | 341 | +25.71 | 1.085 | 14.82R | 1.73 | 31.7% |
| DI-blocked only | 221 | -24.51 | 0.775 | 36.48R | -0.67 | 28.5% |

The blocked cohort earns -0.111R per trade in discovery against +0.205R for
the admitted cohort. Its forward returns are also negative at every horizon
for P1: -0.14 pips at 5 minutes widening to -2.12 pips at 24 hours. So the
premise "DI is blocking good trades" is false in this window; it is filtering
out a genuinely worse cohort.

The period split, however, shows the gate is not a stable edge:

| Window | Baseline R/DD | No-DI R/DD | Blocked-only R/DD |
|---|---:|---:|---:|
| Discovery 2015-2021 | 3.59 | 1.73 | -0.67 |
| Validation 2021-2024 | 2.36 | 3.10 | 0.28 |
| Untouched 2024-2026 | 2.31 | 4.48 | 1.20 |

Since 2021 the DI test has been a drag rather than a filter. This is the one
part of the operator's intuition that the data supports — but it argues for
reviewing the DI gate directly, not for replacing it with a correlated pair's
signal.

## 7. The stronger version: substitute the pair's DI state

Because event coincidence is too rare, the same idea was tested at state
level: use pair B's H4 DI[-2] sign, mapped through the correlation sign, as
the directional gate. This has an observation on every bar and is the fairest
large-sample version of the proposal.

| Discovery 2015-2021 | Trades | Net R | R/DD | Validation R | Untouched R |
|---|---:|---:|---:|---:|---:|
| Baseline | 226 | +46.37 | 3.59 | +30.04 | +22.39 |
| No DI test | 341 | +25.71 | 1.73 | +30.28 | +38.87 |
| USD/CHF replaces DI | 222 | +33.06 | 3.01 | +9.01 | +5.58 |
| GBP/USD replaces DI | 227 | +28.33 | 1.33 | +22.01 | +20.14 |
| EUR/JPY replaces DI | 212 | +28.87 | 2.73 | +27.38 | +8.53 |
| GBP/JPY replaces DI | 223 | +29.86 | 2.78 | +36.07 | +20.38 |
| EUR/JPY OR | 268 | +51.02 | 4.46 | +39.93 | +16.09 |
| GBP/JPY OR | 275 | +56.09 | 4.84 | +39.76 | +20.14 |
| GBP/USD OR | 268 | +48.78 | 3.70 | +31.80 | +26.15 |
| AUD/USD OR | 278 | +48.77 | 3.63 | +29.30 | +16.35 |
| USD/CHF AND | 179 | +41.28 | 3.82 | — | — |

Replacing EUR/USD's DI with another pair's DI is worse for every pair. That is
expected: the two DI signs agree only 56%-77% of the time, and the
disagreement is where the replacement does damage. The agreement rate tracks
the correlation ranking exactly — USD/CHF 77.1%, GBP/USD 73.3%, AUD/USD 69.6%,
USD/CAD 67.3%, USD/JPY 64.6%, EUR/JPY 63.0%, AUD/JPY 56.6%, GBP/JPY 55.7%.

OR-combining the two DI states is the only variant that beats baseline in
discovery, and it does so for EUR/JPY and GBP/JPY. It does not survive:

- The two winners are not the correlated pairs. GBP/JPY's correlation with
  EUR/USD is 0.154, the weakest in the study, and its DI sign agrees with
  EUR/USD's only 55.7% of the time — barely better than a coin flip. EUR/JPY
  is 0.406 and 63.0%, weaker than USD/CHF, GBP/USD, and AUD/USD, all of which
  do worse. A correlation-based information channel should rank the other way.
- In the untouched window both give back the gain: EUR/JPY +16.09R and
  GBP/JPY +20.14R against baseline +22.39R, with R/DD 1.23 and 1.79 against
  no-DI's 4.48. The added trades are 177 and 191 respectively, earning
  +0.093R and +0.113R each — roughly the blocked cohort's long-run average,
  not a selected subset.
- Eight pairs times three modes were scanned. Two discovery winners at
  t ≈ 1.8-1.9 are what that scan produces by chance.

AND-combining makes the gate more selective and lowers net R for every pair
except USD/CHF, where the R/DD gain (3.82 vs 3.59) is small and within noise.

## 8. Interpretation

The proposal fails for three independent reasons, each sufficient on its own:

1. **No lead.** Correlated pairs are contemporaneous. There is no lagged
   information for a cross-pair signal to exploit.
2. **No directional content.** Pair-B entries do not predict EUR/USD's
   forward return at trading horizons, so confirming with them does not
   identify better trades.
3. **No positive subset to select.** The DI-blocked cohort is negative in the
   window where DI worked, and the confirmation touches only 1%-3% of it.

The deeper reason is architectural. P1/P2's measured edge is not directional
forecasting — its own entries have near-zero fixed-horizon forward drift. The
edge comes from the exit engine's asymmetric management of the position path.
A correlated pair's *entry* signal carries no information about the path that
EUR/USD will take after entry, which is the part that determines P&L.

## 9. What this does not test

- Intermediate confirmation granularities, such as pair B's coarse H4 regime
  without its M5 trigger. These were not run; the two ends of the spectrum
  (rare entry event, always-on DI state) were.
- Pair B's signal as a position-size or portfolio overlay rather than an
  entry gate.
- Long-horizon (multi-day) holding, where the 24-hour forward-return
  differences do not apply.
- EUR/JPY and GBP/JPY standalone P1/P2 viability. They were never in the pair
  registry; this study only used their signals.

## 10. Recommendation

1. Do not implement cross-pair confirmation as an entry gate. Keep the
   production entry path unchanged.
2. Treat the DI gate as an open question on its own. Its contribution is
   period-dependent (strong 2015-2020, negative since 2021). If the DI term is
   revisited, the honest test is a direct relaxation or a time-varying
   version, evaluated on the same three windows — not a proxy from another
   pair.
3. If more EUR/USD opportunities are the objective, the evidence points at
   exit-path management and at position-level diversification, not at
   additional correlated entry signals.

## Reproduction

```
python3 -m research.oanda_rule_based.cross_pair_correlation
python3 -m research.oanda_rule_based.cross_pair_signals EUR_USD USD_CHF GBP_USD AUD_USD USD_CAD USD_JPY EUR_JPY GBP_JPY AUD_JPY
python3 -m research.oanda_rule_based.cross_pair_gate_study scan --jobs 6
python3 -m research.oanda_rule_based.cross_pair_gate_study state --jobs 6
python3 -m research.oanda_rule_based.cross_pair_event_study
```

Artifacts: `artifacts/oanda_rule_based/cross_pair_gate/`
(`correlation.json`, `signals/`, `scan.csv`, `scan.json`, `state_scan.csv`,
`state_scan.json`, `event_study.json`, `anchors_full.json`).
