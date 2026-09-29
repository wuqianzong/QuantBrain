# P1/P2 AUD/JPY parameter study

Date: 2026-09-29

## Decision

AUD/JPY is **rejected for production P1/P2 trading**. P2 fails discovery. P1
is positive across the aggregate discovery, validation, and untouched test
windows, but the untouched result is concentrated in 2026 and a few large
winners. Adding it to the existing EUR/USD plus USD/JPY replay increases
realized portfolio drawdown and reduces portfolio profit factor despite low
return correlation.

No AUD/JPY pair is added to the production registry or console.

## Protocol and execution model

- OANDA AUD/JPY M5 bid and ask: 871,274 aligned bars from 2015-01 through
  2026-09-04, plus 19,869 direct OANDA H4 bars.
- M15 signal bars are causally aggregated from three complete M5 bars.
- Signals start 2015-04-01 after warm-up.
- Production `RuleBasedTrendEntries`, `UptrendExitFamily`, and
  `DowntrendExitFamily` are used directly.
- Fills use the executable side of bid/ask bars plus 0.1 pip slippage per side.
- JPY P&L and initial risk are converted to USD using synchronized USD/JPY M5
  mid quotes before account-currency exit thresholds are evaluated.
- Discovery: 2015-2020. Validation: 2021-2023. Untouched test: 2024-01-01
  through 2026-09-04.
- Price distances use the common-window median H4 ATR ratio. AUD/JPY's factor
  versus EUR/USD is 123.908629442.
- All runs used at most two single-threaded workers.

## Direction selection

The scaled discovery baselines separate clearly:

| Discovery 2015-2020 | Trades | PF | Net R | t-stat | Max DD |
|---|---:|---:|---:|---:|---:|
| P1 | 111 | 1.103 | +12.93 | 0.83 | 11.12R |
| P2 | 121 | 0.686 | -23.36 | -1.74 | 27.81R |

P2 is rejected without further tuning. It loses in four of six discovery
years, and the loss is too broad to justify a parameter search.

## P1 tests and frozen candidate

An H4 EMA200 regime guard was tested because below-EMA200 discovery entries
contributed almost nothing. It failed validation: through 2023 it reduced PF
from 1.171 to 1.023, reduced net return from +23.07R to +8.88R, and increased
drawdown. The guard is rejected.

A bounded exit-threshold neighborhood was then tested using the unchanged P1
entry rules:

| Exit scale | Discovery PF / R | Validation PF / R | Through-2023 max DD |
|---:|---:|---:|---:|
| **0.75** | **1.242 / +16.36R** | **1.345 / +12.87R** | **12.79R** |
| 1.00 | 1.102 / +12.84R | 1.272 / +10.23R | 13.42R |
| 1.25 | 1.119 / +11.62R | 1.330 / +12.42R | 12.97R |

The 0.75 setting improves both pre-holdout windows and lies inside a profitable
neighborhood, so it was frozen before the 2024-2026 test. Its candidate values
were:

```json
{
  "instrument": "AUD_JPY",
  "enabled_profiles": [1],
  "profile_1_units": 1000.0,
  "profile_1_exit_threshold_scale": 0.75,
  "entries": {
    "profile1_target_price_distance": 6.1954314721,
    "profile1_minimum_stop_distance": 0.3717258883,
    "stop_atr_multiple": 1.5
  },
  "exits": {
    "profile1_initial_target_price_distance": 6.1954314721
  }
}
```

## Frozen result

| Window | Trades | PF | Net R | t-stat | Max DD |
|---|---:|---:|---:|---:|---:|
| Discovery 2015-2020 | 111 | 1.242 | +16.36 | 1.04 | 8.90R |
| Validation 2021-2023 | 80 | 1.345 | +12.87 | 0.99 | 12.79R |
| Untouched test 2024-2026 | 70 | 1.130 | +13.08 | 1.02 | 9.98R |
| Full 2015-2026 | 261 | 1.245 | +42.31 | 1.76 | 14.28R |

The aggregate table is insufficient for promotion. At fixed 1,000-unit sizing,
2024 loses $14.73 at PF 0.762 and 2025 loses $11.67 at PF 0.818. Partial-year
2026 supplies $44.77 and nearly all of the untouched profit. Removing the best
untouched trade leaves PF 1.040; removing the best three leaves -$14.82 and PF
0.895; removing the best five leaves -7.48R and PF 0.747.

## Portfolio contribution

Realized trade P&L correlation is low, as expected for the original
diversification hypothesis:

| Frequency | vs EUR/USD | vs USD/JPY |
|---|---:|---:|
| Weekly | +0.013 | +0.045 |
| Monthly | -0.038 | +0.143 |
| Quarterly | -0.022 | +0.082 |
| Annual | -0.068 | -0.184 |

Low correlation alone is not enough. On synchronized daily realized P&L,
adding AUD/JPY to EUR/USD plus USD/JPY changes portfolio PF from 1.482 to 1.437
and maximum drawdown from $65.85 to $81.24. Financing and wider-slippage stress
were not run because the candidate already fails tail and portfolio robustness;
both costs can only weaken it.

## Reproduction

```bash
python -m research.oanda_rule_based.download_oos audjpy
python -m research.oanda_rule_based.audjpy_parameter_search \
  --name p1_exit075_full --profiles 1 \
  --profile1-exit-threshold-scale 0.75 --end 2026-09-05
python -m research.oanda_rule_based.audjpy_parameter_search \
  --name p1_baseline_full --profiles 1 --end 2026-09-05
```
