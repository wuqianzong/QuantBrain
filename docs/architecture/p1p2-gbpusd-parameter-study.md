# P1/P2 GBP/USD parameter study

Date: 2026-09-29

## Decision

GBP/USD is **rejected for production P1/P2 trading**. P1 failed during
discovery with the same multi-year losing signature that rejected USD/CAD's
P1. A diagnosed, economically-motivated P2 candidate (a raised H4 RSI floor)
clearly beat the unchanged baseline, but its own validation window is
outright negative and its tail robustness is weak in both discovery and the
untouched test. GBP/USD is therefore not added to the production pair
registry or enabled in the console.

This rejection preserves the chronological research protocol: the RSI floor
was frozen using only discovery-window evidence before the validation and
untouched-test windows were opened, exactly as for USD/CAD and USD/JPY.

## Protocol and execution model

- OANDA GBP/USD M5 bid and ask: 869,042 aligned bars from 2015-01 through
  2026-09-05, plus direct OANDA H4 history for warm-up and signals. The
  previously downloaded 2019-2025 GBP/USD data was insufficient for this
  protocol's 2015-2020 discovery window and was extended.
- Signals start 2015-04-01 after warm-up.
- Production `RuleBasedTrendEntries`, `UptrendExitFamily`, and
  `DowntrendExitFamily` are used directly, via `gbpusd_parameter_search.py`
  (built from the USD/JPY/USD/CAD template).
- Fills use the executable side of bid/ask bars plus 0.1 pip slippage per
  side. GBP/USD shares EUR/USD's USD quote currency, so no JPY-style
  price-to-USD conversion is needed.
- Discovery: 2015-2020. Validation: 2021-2023. Untouched test: 2024-01-01
  through 2026-09-05.
- Price distances were normalized by the common-window median H4 ATR ratio.
  GBP/USD's factor versus EUR/USD is 1.305838 (matches the earlier
  single-factor portability check recorded in
  `p1p2-multi-currency-parameter-inventory.md` section 10).
- All runs used at most two single-threaded workers.

## Baseline and profile selection

The scaled two-profile discovery baseline produced 196 trades, PF 0.998, and
+4.37R -- flat. Splitting the profiles identified no usable P1 edge:

| Discovery 2015-2020 | Trades | PF | Net R | Max DD |
|---|---:|---:|---:|---:|
| Scaled P1 | 119 | 0.884 | -5.33 | 18.38R |
| Scaled P2 | 92 | 1.100 | +4.96 | 15.44R |

P1 lost in three consecutive years -- 2017 (-5.60R), 2018 (-5.28R), 2019
(-3.44R) -- the same multi-year losing signature that rejected USD/CAD's P1.
P1 was rejected at this point without a parameter search, for the same
reason: fitting a wide grid to a structurally losing direction would be
curve fitting, not calibration.

## P2 RSI-floor diagnostic

Unlike USD/JPY's P2 fix (a clean "stop shorting above the long-term trend
reference" story) or USD/CAD's (a bounded RSI band), GBP/USD's 2017 losers
did not separate cleanly by entry RSI, ADX, or EMA200 position -- losses
appeared across the full range of each, consistent with 2017 being a broadly
difficult year for GBP/USD (deep in Brexit-referendum aftermath volatility)
rather than a diagnosable regime. However, aggregating net R by entry H4 RSI
across the full discovery window revealed a real, monotonic gradient:

| Discovery RSI band | Trades | PF | Net R |
|---|---:|---:|---:|
| 30-40 | 12 | 0.315 | -6.10 |
| 35-45 | 32 | 0.769 | -4.48 |
| 40-50 | 46 | 0.990 | -0.25 |
| 40-55 | 66 | 1.210 | +7.43 |
| 45-60 | 47 | 1.447 | +10.29 |
| 50-60 | 27 | 1.726 | +8.56 |

The pattern improves monotonically with RSI rather than peaking at an
interior band, so a raised floor (not a bounded window) was tested:

| RSI floor (ceiling unchanged at 75) | Trades | PF | Net R | t-stat |
|---:|---:|---:|---:|---:|
| 32 (current default) | 92 | 1.100 | +4.96 | 0.37 |
| 35 | 86 | 1.190 | +8.55 | 0.64 |
| 40 | 80 | 1.271 | +11.05 | 0.85 |
| 42 | 66 | 1.397 | +12.81 | 1.06 |
| **45** | **54** | **1.509** | **+13.03** | **1.15** |
| 48 | 43 | 1.577 | +11.42 | 1.09 |
| 50 | 34 | 1.787 | +11.31 | 1.18 |

Net R peaks near floor=45 before edging down as the sample shrinks further;
45 was frozen as the candidate (`profile2_trend_rsi_min=45.0`) before
opening the validation window.

## Results

| Window | Trades | PF | Net R | t-stat | PF ex-best-5 |
|---|---:|---:|---:|---:|---:|
| Discovery 2015-2020 | 56 | 1.398 | +11.01 | 0.96 | 0.750 |
| **Validation 2021-2023** | **45** | **0.923** | **-2.00** | **-0.20** | **0.267** |
| Untouched test 2024-2026 | 32 | 2.058 | +16.94 | 1.57 | 0.854 |
| Full 2015-2026 | 133 | 1.372 | +25.95 | 1.39 | 1.038 |

The validation window is outright negative, driven by a severe, statistically
strong 2023 loss (14 trades, PF 0.156, -8.88R, t=-3.37) offset only by an
implausibly strong 2022 (11 trades, PF 6.514, +12.26R -- a small-sample
outlier year, not a stable result). Both discovery and the untouched test
have weak tail robustness: removing each window's best 5 trades drops PF
below 1.0 in discovery (0.750) and close to it in the untouched test (0.854).
The full-period aggregate (PF 1.372, PF ex-best-5 1.038) looks adequate only
because the untouched test's strong 2024 (+15.38R) and 2026 partial year
happen to outweigh 2021's and 2023's losses -- exactly the kind of
high-variance, year-to-year whipsaw (2021 -5.38R, 2022 +12.26R, 2023 -8.88R,
2024 +15.38R, 2025 +0.09R) that indicates noise rather than a stable edge.

The unchanged P2 baseline is worse across every window, confirming the RSI
floor is a real improvement over the status quo -- but this does not rescue
the candidate, per the same standard applied to USD/CAD:

| P2 baseline window | Trades | PF | Net R |
|---|---:|---:|---:|
| Discovery 2015-2020 | 92 | 1.100 | +4.96 |
| Validation 2021-2023 | 75 | 0.835 | -7.40 |
| Untouched test 2024-2026 | 52 | 1.229 | +7.05 |
| Full 2015-2026 | 219 | 1.037 | +4.61 |

Because the frozen candidate failed the validation window before reaching
financing/slippage stress tests, those later tests were not run -- they can
only reduce an already inadequate result.

## Candidate parameters (not promoted)

```json
{
  "instrument": "GBP_USD",
  "enabled_profiles": [2],
  "entries": {
    "profile2_trend_rsi_min": 45.0,
    "profile1_target_price_distance": 0.0653,
    "profile1_minimum_stop_distance": 0.003918,
    "profile2_target_price_distance": 0.0261
  },
  "exits": {
    "profile2_initial_target_price_distance": 0.0261,
    "profile2_macd_price_floor": 0.0001306
  },
  "profile_2_exit_threshold_scale": 1.0
}
```

Recorded for reference only; not added to `config/p1p2_pairs.production.json`
or the console.

## Addendum 2026-09-30: exit tuning across rejected pairs (no pair rescued)

Diagnosis (`p1p2_exit_discrimination.py`, `p1p2_exit_branch_diagnosis.py`)
showed that in 2015-2020 several rejected profiles had entries as good as
EUR/USD's (exit-free barrier score) but the dynamic exit converted less of
it: it adds value over a plain +2R/-1R bracket only on EUR/USD P1, keeps
1.1-1.5R of trades that became 2R trends on rejected pairs vs 1.85R on
EUR/USD P1, and closes more of those trades through the uncertain branch.

A pre-registered exit search (`exit_tuning_rejected_pairs.py`) covered the
five rejected profiles with a positive entry edge (AUD/JPY P1, AUD/USD P1,
USD/CHF P1, GBP/USD P2, USD/CAD P2): `exit_threshold_scale` in {0.5, 0.75,
1.0, 1.5, 2.0} and `processed_extrema_groups` in {2, 3, 4}, 30 discovery
runs. Selection required +5R over default, PF >= 1.15, a profitable grid
neighbour, and positive net R after removing the best 3 trades. Four
profiles produced no qualifying setting; their raw improvements (e.g.
AUD/USD P1 scale 1.5, +15.6R) disappeared once the best 1-3 trades were
removed. Only GBP/USD P2 at scale 0.5 qualified (discovery PF 1.307,
+14.22R). Its later windows had already been opened by this study, so the
check below is informative but not pristine:

| GBP/USD P2 | 2015-2020 | 2021-2023 | 2024-2026 | Full |
|---|---|---|---|---|
| Default exit | PF 1.100, +4.96R | PF 0.835, -7.40R | PF 1.229, +7.05R | PF 1.037, +4.61R |
| Exit scale 0.5 | PF 1.307, +14.22R | PF 0.939, -2.59R | PF 1.181, +4.91R | PF 1.142, +16.53R |

Validation stays negative, the 2024-2026 result is slightly worse than the
default, and the dominant 2023 loss (-14.24R) is unchanged. GBP/USD remains
rejected. AUD/USD P1 and USD/CHF P1 produced no candidate, so their untouched
windows were not spent.

## Reproduction

```bash
python -m research.oanda_rule_based.download_oos gbpusd
python -m research.oanda_rule_based.gbpusd_parameter_search
python -m research.oanda_rule_based.gbpusd_parameter_search \
  --name p2_baseline_full --profiles 2 --end 2026-09-05
python -m research.oanda_rule_based.gbpusd_parameter_search \
  --name p2_rsi45_full --profiles 2 \
  --entry-json '{"profile2_trend_rsi_min":45.0}' \
  --end 2026-09-05
```

Machine-readable ledgers are in `artifacts/oanda_rule_based_gbpusd/`.
