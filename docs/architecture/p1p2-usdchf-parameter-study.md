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

## Reproduction

```bash
python -m research.oanda_rule_based.download_oos usdchf
python -m research.oanda_rule_based.usdchf_parameter_search \
  --name discovery_scaled_p1 --profiles 1 --end 2021-01-01
python -m research.oanda_rule_based.usdchf_parameter_search \
  --name discovery_scaled_p2 --profiles 2 --end 2021-01-01
```
