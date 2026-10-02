# P1/P2 USD/CHF parameter study

Date: 2026-09-29

## Decision

USD/CHF is **rejected during discovery**. Neither profile establishes a base
edge strong enough to justify parameter tuning. Validation (2021-2023) and the
2024-2026 holdout remain unopened, and USD/CHF is not added to the production
pair registry or console.

## Protocol

- OANDA USD/CHF M5 bid and ask: 860,067 aligned bars from 2015-01 through
  2026-09-04, plus 19,871 direct OANDA H4 bars.
- Signals begin 2015-04-01 after warm-up.
- Production entry and exit engines are used directly.
- Fills use historical bid/ask plus 0.1 pip slippage per side.
- CHF P&L and initial risk are converted to USD at the executable USD/CHF
  price before account-currency exit thresholds are evaluated.
- Price distances use the common-window median H4 ATR ratio. USD/CHF's factor
  versus EUR/USD is 0.849238579.
- Discovery is 2015-2020. All runs used two or fewer single-threaded workers.

## Discovery result

| Profile | Trades | PF | Net R | t-stat | Max DD |
|---|---:|---:|---:|---:|---:|
| P1 | 109 | 1.047 | +1.84 | 0.12 | 20.75R |
| P2 | 107 | 0.627 | -25.98 | -1.91 | 29.59R |

P1's small aggregate gain is not stable. It loses -3.31R in 2016, -9.49R in
2017, and -6.87R in 2018. Its profitable 2015, 2019, and 2020 segments merely
offset that three-year drawdown. P2 loses in four of six years and has no
credible starting edge.

The study therefore stops before tuning RSI, regime, stop, target, or exit
parameters. Searching those values against a near-zero or negative baseline
would create a high risk of false discovery, especially given USD/CHF's known
policy-intervention regimes.

## Addendum 2026-09-29: P1 EMA200 entry gate (rejected at validation)

A pooled diagnostic across the five rejected pairs' P1 discovery ledgers
(USD/CAD, AUD/JPY, USD/CHF, GBP/USD, AUD/USD) found that longs entered with
price below the H4 EMA200 outperformed longs entered above it (pooled PF 1.350
vs 0.816), and the gap survived stratification by entry DI spread and ADX
quartile -- i.e. it was not redundant with the entry's existing `+DI > -DI`
and `-DI > 10` gates, which confirm direction but do not measure extension.
USD/CHF showed the starkest single-pair gap (PF 2.355 vs 0.571), and its
validation and holdout windows were still unopened, so it was tested.

Pre-registered candidate: scaled P1 baseline plus a research-only
`p1_require_below_ema200` gate (reject when ask >= H4 EMA200, before the
per-H4 entry slot is consumed, mirroring production's
`profile2_require_below_ema200`); exit threshold scale 1.0; nothing else
changed. Validation had to reach PF > 1 and positive net R before the
holdout could be opened.

| Window | Trades | PF | Net R | t-stat | Max DD |
|---|---:|---:|---:|---:|---:|
| Discovery 2015-2020 | 40 | 2.402 | +22.01 | 2.08 | 6.04R |
| **Validation 2021-2023** | **16** | **0.484** | **-6.19** | **-1.19** | -- |

Validation failed with no positive year (2021 -2.83R, 2022 -0.05R, 2023
-3.31R); removing its single best trade leaves -9.63R. The 2024-2026 holdout
remains unopened.

The effect itself is not a stable structural property. On already-opened
data it reverses sign between periods for the pairs where both periods are
available: EUR/USD P1 favoured above-EMA200 entries in 2015-2020 (PF 1.573
vs 1.145) and below-EMA200 entries in 2021-2026 (2.227 vs 1.286); AUD/JPY P1
did the same (1.381 vs 1.015, then 3.909 vs 1.077). Which side of the
long-term trend pays is regime-dependent, so a static EMA200 gate fitted to
one period should not be expected to transfer. Do not revive it as a generic
"anti-extension" fix without a regime-conditional hypothesis tested on
unopened data.

## Reproduction

```bash
python -m research.oanda_rule_based.usdchf_parameter_search \
  --name p1_below200_discovery --profiles 1 --p1-require-below-ema200 --end 2021-01-01
python -m research.oanda_rule_based.usdchf_parameter_search \
  --name p1_below200_through2023 --profiles 1 --p1-require-below-ema200 --end 2024-01-01
python -m research.oanda_rule_based.download_oos usdchf
python -m research.oanda_rule_based.usdchf_parameter_search \
  --name discovery_scaled_p1 --profiles 1 --end 2021-01-01
python -m research.oanda_rule_based.usdchf_parameter_search \
  --name discovery_scaled_p2 --profiles 2 --end 2021-01-01
```
