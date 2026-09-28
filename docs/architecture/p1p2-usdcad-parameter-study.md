# P1/P2 USD/CAD parameter study

Date: 2026-09-29

## Decision

USD/CAD is **rejected for production P1/P2 trading**. Neither profile has
reliable evidence of an edge. P1 failed during discovery. A bounded P2 RSI
candidate improved discovery and validation, but failed the previously
untouched 2024-2026 test. USD/CAD is therefore not added to the production pair
registry or enabled in the console.

This rejection preserves the chronological research protocol. No rule was
selected from the failed holdout, and the positive 2026 partial year is not
used to repair losses in 2024 and 2025.

## Protocol and execution model

- OANDA USD/CAD M5 bid and ask: 873,275 aligned bars from 2015-01 through
  2026-09-04, plus direct OANDA H4 history for warm-up and signals.
- Signals start 2015-04-01 after warm-up.
- Production `RuleBasedTrendEntries`, `UptrendExitFamily`, and
  `DowntrendExitFamily` are used directly.
- Fills use the executable side of bid/ask bars plus 0.1 pip slippage per side.
- CAD P&L and initial risk are converted to USD at the executable price before
  account-currency exit thresholds are evaluated.
- Discovery: 2015-2020. Validation: 2021-2023. Untouched test: 2024-01-01
  through 2026-09-04.
- Price distances were normalized by the common-window median H4 ATR ratio.
  USD/CAD's factor versus EUR/USD is 1.078172589.
- All runs used at most two single-threaded workers.

## Baseline and profile selection

The scaled two-profile discovery baseline produced 211 trades, PF 0.991, and
-5.85R. Splitting the profiles identified no usable P1 edge:

| Discovery 2015-2020 | Trades | PF | Net R | Max DD |
|---|---:|---:|---:|---:|
| Scaled P1 | 129 | 0.871 | -17.12 | 31.99R |
| Scaled P2 | 98 | 1.111 | +9.56 | 14.02R |

P1 was rejected at this point. It lost throughout 2017-2019, so a wide
parameter optimizer would have been curve fitting rather than calibration.

## Frozen P2 candidate

Discovery diagnostics suggested that P2 shorts entered with H4 RSI between 35
and 45 behaved better than entries outside that band. Nearby bands remained
positive, which supported a bounded test rather than a sharp optimized point:

| Discovery RSI band | Trades | PF | Net R |
|---|---:|---:|---:|
| 32-45 | 53 | 1.388 | +12.89 |
| **35-45** | **48** | **1.507** | **+14.69** |
| 35-50 | 63 | 1.143 | +8.47 |

Exit threshold scales 0.75, 1.0, and 1.25 gave similar validation results.
The simplest unchanged value, 1.0, was frozen. The resulting candidate changed
only these entry values from the scaled pair baseline:

```json
{
  "instrument": "USD_CAD",
  "enabled_profiles": [2],
  "entries": {
    "profile2_trend_rsi_min": 35.0,
    "profile2_trend_rsi_max": 45.0
  },
  "profile_2_exit_threshold_scale": 1.0
}
```

## Results

| Window | Trades | PF | Net R | t-stat | Max DD |
|---|---:|---:|---:|---:|---:|
| Discovery 2015-2020 | 48 | 1.507 | +14.69 | 1.27 | 6.01R |
| Validation 2021-2023 | 33 | 1.225 | +1.42 | 0.18 | 8.71R |
| **Untouched test 2024-2026** | **21** | **0.710** | **-2.99** | **-0.46** | **6.33R** |
| Full 2015-2026 | 102 | 1.254 | +13.12 | 0.85 | 15.97R |

The untouched test failed in both complete years: 2024 returned -4.30R at PF
0.480, and 2025 returned -0.94R at PF 0.670. The partial 2026 result was +2.26R
from only three trades. Removing the best untouched trade reduces the test to
-6.40R and PF 0.533, confirming weak tail robustness.

The unchanged P2 baseline was worse, but this does not rescue the candidate:

| P2 baseline window | Trades | PF | Net R | Max DD |
|---|---:|---:|---:|---:|
| Discovery 2015-2020 | 98 | 1.111 | +9.56 | 14.02R |
| Validation 2021-2023 | 58 | 0.803 | -9.09 | 14.80R |
| Untouched test 2024-2026 | 39 | 0.645 | -7.50 | 20.03R |
| Full 2015-2026 | 195 | 0.932 | -7.03 | 36.34R |

Because the frozen candidate failed before financing and wider-slippage stress,
those later tests were not run. They can only reduce an already inadequate
result. The next pair in the precommitted expansion order is AUD/JPY.

## Reproduction

```bash
python -m research.oanda_rule_based.download_oos usdcad
python -m research.oanda_rule_based.usdcad_parameter_search \
  --name p2_baseline_full --profiles 2 --end 2026-09-05
python -m research.oanda_rule_based.usdcad_parameter_search \
  --name p2_rsi35_45_full --profiles 2 \
  --entry-json '{"profile2_trend_rsi_min":35,"profile2_trend_rsi_max":45}' \
  --end 2026-09-05
```
