# W/M double-pattern edge study

Date: 2026-09-30

## Decision

Do not trade W bottoms or M tops as a standalone strategy on the tested FX
majors. No timeframe passed chronological validation. The apparent visual rule
has a high hit rate because its natural target is often smaller than its stop,
but the payoff-weighted expectancy is negative.

M15 AUD/USD is a research lead only. It was profitable in the 2024-2026 final
test and beat matched random entries in that period, but it lost badly during
both 2015-2020 and 2021-2023. Its recent result is a regime-specific reversal,
not a replicated edge.

## Data and causal definition

The study uses OANDA bid and ask candles for EUR/USD, GBP/USD, AUD/USD,
NZD/USD, USD/CAD, USD/CHF and USD/JPY from January 2015 through 4 September
2026. It tests M15, H1, H4 and D1.

A W requires two confirmed swing lows and an M requires two confirmed swing
highs. Each swing is confirmed only after price reverses by a configured ATR
distance. The second extreme must be within a configured ATR tolerance of the
first. Entry occurs only after the second pivot has been confirmed and a close
breaks the intervening neckline. Execution is at the next bar's ask for a long
or bid for a short. The test includes the historical bid/ask spread, 0.1 pip of
slippage per side, a conservative financing charge, stop-first handling when a
bar touches stop and target, and one position per pair.

This corrects the earlier `round6_surge_wm.py` experiment, which retained the
pivot's historical bar but did not retain the later bar when the pivot became
knowable. The new audit verifies every entry occurs after the signal and every
signal occurs at or after second-pivot confirmation.

## Research protocol

- Parameter selection: 2015-2020 only.
- Validation: 2021-2023.
- Final untouched test: 2024 through 4 September 2026.
- Parameter grid: pivot reversal 1.0/1.5/2.0 ATR, extreme tolerance
  0.25/0.50/0.75 ATR, stop padding 0.25/0.50 ATR, and target 0.75/1.0 pattern
  height.
- The final-period signals are also compared with 300 matched random-entry
  draws per pair using the same side count, stop/target geometry, holding cap
  and trading costs.

## Results

The table reports the design-selected specification for each timeframe and its
portfolio result in each chronological window. Returns are in initial-risk
units (`R`).

| Timeframe | Window | Trades | Mean R | Profit factor | Sharpe | Total R |
|---|---|---:|---:|---:|---:|---:|
| M15 | Design | 697 | -0.115 | 0.74 | -1.28 | -80.0 |
| M15 | Validation | 349 | -0.159 | 0.65 | -1.77 | -55.5 |
| M15 | Final test | 301 | -0.038 | 0.90 | -0.43 | -11.5 |
| H1 | Design | 650 | -0.025 | 0.92 | -0.32 | -16.0 |
| H1 | Validation | 377 | -0.074 | 0.78 | -1.01 | -27.8 |
| H1 | Final test | 304 | -0.114 | 0.69 | -1.47 | -34.6 |
| H4 | Design | 621 | -0.019 | 0.94 | -0.21 | -11.7 |
| H4 | Validation | 310 | -0.165 | 0.62 | -1.80 | -51.1 |
| H4 | Final test | 287 | -0.068 | 0.82 | -0.76 | -19.4 |
| D1 | Design | 238 | -0.077 | 0.75 | -0.63 | -18.3 |
| D1 | Validation | 134 | -0.044 | 0.85 | -0.37 | -5.8 |
| D1 | Final test | 109 | -0.182 | 0.53 | -1.46 | -19.8 |

The final test was negative even before modeled execution and financing costs:
mean midpoint R was +0.025 on M15, -0.076 on H1, -0.026 on H4 and -0.122 on
D1. The small M15 gross return was below its 0.053 R average execution cost;
the other timeframes were intrinsically negative before costs.

W and M directions both failed. On H1 final test, W averaged -0.120 R and M
-0.108 R. On H4, W averaged -0.066 R and M -0.070 R. There is no evidence that
one letter should replace the other as a standalone rule.

## Pair assessment

No pair was profitable and stable across design, validation and final test.
EUR/USD was mildly positive on H4 in the final test (+0.030 R per trade, profit
factor 1.09) but lost in validation and did not beat matched random entries.
USD/JPY was negative on every tested timeframe in the final period.

The clearest recent exception was:

| Pair/timeframe | 2015-2020 mean R | 2021-2023 mean R | 2024-2026 mean R | Random-entry p-value |
|---|---:|---:|---:|---:|
| AUD/USD M15 | -0.233 | -0.187 | +0.228 | 0.017 |

This abrupt, late-arriving reversal is consistent with a temporary market
regime. Selecting it after seeing the final test would be pair and timeframe
cherry-picking. GBP/USD H4 was another weak lead (+0.108 R, random-entry
`p=0.066`) but also lost in validation.

## Practical use

The shape can remain a descriptive feature inside a broader independent W/M
model. The next legitimate question is conditional: does a confirmed W/M
improve a reversal entry when combined with regime, momentum, volatility,
session and higher-timeframe context? It should not be deployed as a standalone
strategy based on this evidence.

The independent follow-up with RSI and MACD confirmation is documented in
[W/M strategy with RSI and MACD confirmation](wm-rsi-macd-study.md). Those
indicators reduce some losses but do not produce a stable positive strategy.

## Reproducibility

- Study code: `research/fx_lab/wm_shape_study.py`
- Full results: `artifacts/fx_lab/wm_shape_study_20260930/results.json`
- Trade ledger: `artifacts/fx_lab/wm_shape_study_20260930/trades.csv.gz`
- Parameter grid: `artifacts/fx_lab/wm_shape_study_20260930/grid.csv.gz`
- Causality audit: `artifacts/fx_lab/wm_shape_study_20260930/audit.json`
