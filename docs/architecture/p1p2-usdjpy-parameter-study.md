# P1/P2 USD/JPY parameter study

Date: 2026-09-28

## Decision

USD/JPY **Profiles 1 and 2** are enabled for monitored practice trading. The
selected P1 setting keeps the EUR/USD entry logic, converts price distances to
the USD/JPY volatility scale, and activates the dynamic exit family at 0.75
times the legacy account-currency thresholds. The selected P2 setting rejects
shorts above the H4 EMA200 and raises the H4 entry RSI floor from 32 to 40;
its exit threshold scale remains 1.0.

Both candidates passed the previously untouched 2024-2026 time test. P2 has
only 14 trades in that test and remains dependent on occasional long-tail
winners, so its initial practice size stays at 1,000 units. This is evidence
for one instrument-specific configuration, not evidence that P1/P2 transfers
generally across FX.

## Protocol and execution model

- OANDA USD/JPY M5 bid and ask: 870,137 aligned bars, 2015-01 through
  2026-09-04.
- Signals start 2015-04-01 after warm-up. Direct OANDA H4 bars begin in late
  2013.
- Production `RuleBasedTrendEntries`, `UptrendExitFamily`, and
  `DowntrendExitFamily` are used without copied decision rules.
- Fills use the executable side of historical bid/ask bars plus 0.1 pip
  slippage per side. JPY pip size is 0.01.
- Quote-currency P&L is converted to USD before the exit family evaluates its
  account-currency thresholds.
- Discovery: 2015-2020. Validation: 2021-2023. Untouched time test:
  2024-01-01 through 2026-09-04.
- All research ran with at most two single-threaded workers.

## Baselines and direction selection

Literal EUR/USD price constants fail on USD/JPY: 260 trades, PF 0.810,
-16.07R. Scaling fixed price distances by the common-window median H4 ATR
ratio (142.690355) changes the two targets and the P1 stop floor into valid
JPY-scale distances. The scaled two-profile baseline reaches PF 1.062 and
+10.26R in discovery, but is not reliable enough.

Separating the profiles identifies P1 as the useful direction:

| Discovery 2015-2020 | Trades | PF | Net R | Max DD |
|---|---:|---:|---:|---:|
| Scaled P1 | 111 | 1.146 | +7.00 | 7.51R |
| Scaled P2 | 94 | 1.047 | +6.96 | 13.28R |

The original P2 also has a concentrated 2019 failure and is rejected. A later
P2-specific study, recorded below, replaces that baseline with a bearish-regime
candidate.

## P2 bearish-regime study

The original P2 was marginal in discovery and failed badly after 2021. Across
the full sample it produced 203 trades, PF 0.795, -19.67R, and 30.91R maximum
drawdown. Its untouched 2024-2026 slice produced 57 trades at PF 0.594 and
-17.40R. Entry diagnostics showed the structural problem: P2 continued to
short above the H4 EMA200 during persistent USD/JPY advances.

Two changes were tested as a single economic hypothesis:

- `profile2_require_below_ema200=true` permits P2 only when price is below the
  long-term H4 trend reference.
- `profile2_trend_rsi_min=40` rejects shorts after H4 momentum is already too
  depleted. The upper bound remains 75.

The RSI threshold was selected on 2015-2020 discovery. The EMA200 guard was
motivated using both discovery and the initially failed 2021-2023 validation,
so that middle window is correctly labeled adaptive validation rather than a
pristine holdout. The combined rule was frozen before opening 2024-2026.

| P2 candidate window | Trades | PF | Net R | t-stat | Max DD |
|---|---:|---:|---:|---:|---:|
| Discovery 2015-2020 | 40 | 1.522 | +16.04 | 1.37 | 5.52R |
| Adaptive validation 2021-2023 | 9 | 1.488 | +2.07 | 0.37 | 3.00R |
| Untouched test 2024-2026 | 14 | 1.354 | +3.30 | 0.59 | 3.35R |
| Full 2015-2026 | 63 | 1.474 | +21.42 | 1.53 | 5.52R |

The candidate preserved the intended positive skew. Removing the single best
untouched trade leaves USD profit factor 1.050 and approximately flat R; removing
the best three makes the small holdout negative. This winner concentration and
the 14-trade holdout are the main limitations. Under synthetic annual short
financing charges of 5% and 10% of 1,000-unit USD notional, full-sample PF is
1.329 and 1.199 respectively.

The production-faithful combined replay uses P1 exit scale 0.75 and P2 exit
scale 1.0. It produces 311 trades, PF 1.573, +82.56R, t-stat 3.10, and 7.51R
maximum drawdown. Compared with P1 alone, it adds 57 trades and approximately
17.12R without increasing historical maximum drawdown.

Entry relaxations increased frequency but reduced quality. Lowering the P1
above-regime minus-DI gate from 10 to 5 produced 119 trades at PF 1.115.
Raising its RSI ceiling from 68 to 75 produced 121 trades at PF 1.053.
Increasing the below-regime distance gate from 1.5 to 2.5 ATR produced 122
trades at PF 1.120. Raising the below-regime RSI ceiling to 60 produced 153
trades but lost money at PF 0.920. These changes are rejected.

The useful adjustment is earlier exit-family activation. Threshold scales of
0.5, 0.75, 0.85, and 1.0 are all profitable in discovery; 2.0 and 3.0 lose
money. The selected 0.75 point lies inside a broad profitable neighborhood:

| Exit threshold scale | Trades | PF | Net R | Max DD |
|---:|---:|---:|---:|---:|
| 0.50 | 112 | 1.196 | +8.65 | 7.51R |
| **0.75** | **111** | **1.228** | **+11.12** | **7.51R** |
| 0.85 | 111 | 1.186 | +9.01 | 7.51R |
| 1.00 | 111 | 1.146 | +7.00 | 7.51R |
| 2.00 | 109 | 0.922 | -5.33 | 11.84R |

## Frozen result

| Window | Trades | PF | Net R | t-stat | Max DD | PF excluding best 5 |
|---|---:|---:|---:|---:|---:|---:|
| Discovery 2015-2020 | 111 | 1.228 | +11.12 | 0.84 | 7.51R | 0.843 |
| Validation 2021-2023 | 76 | 2.101 | +32.09 | 2.24 | 4.88R | 1.299 |
| Untouched test 2024-2026 | 67 | 1.774 | +22.23 | 1.81 | 4.86R | 1.131 |
| Full 2015-2026 | 254 | 1.621 | +65.44 | 2.83 | 7.51R | -- |

Eleven of twelve calendar years are positive; 2020 is -0.81R. A year-block
bootstrap gives a 95% interval of +3.07R to +8.11R for mean annual return.
The untouched test remains profitable after removing its five best trades,
which is the important long-tail robustness check.

The current OANDA long financing rate reported for USD/JPY is +2.07% annual.
The zero-financing figures above avoid crediting that favorable carry. Under a
synthetic -5% annual charge on every long, full PF remains 1.408 and net
return +44.55R. At -10%, full PF is 1.222 and net return +23.66R.

Realized-return correlation with the existing EUR/USD P1/P2 replay is low:
-0.018 weekly, +0.043 monthly, -0.030 quarterly, and +0.103 annually. This is
realized trade P&L correlation; synchronized mark-to-market portfolio
drawdown remains a release requirement.

## Candidate parameters

Both profiles are enabled. All omitted entry, exit, and snapshot parameters
retain the current defaults.

```json
{
  "instrument": "USD_JPY",
  "enabled_profiles": [1, 2],
  "profile_1_units": 1000.0,
  "profile_2_units": 1000.0,
  "profile_1_exit_threshold_scale": 0.75,
  "profile_2_exit_threshold_scale": 1.0,
  "entries": {
    "profile1_target_price_distance": 7.1345177665,
    "profile1_minimum_stop_distance": 0.4280710660,
    "profile2_target_price_distance": 2.8538071066,
    "profile2_trend_rsi_min": 40.0,
    "profile2_require_below_ema200": true,
    "stop_atr_multiple": 1.5
  },
  "exits": {
    "profile1_initial_target_price_distance": 7.1345177665,
    "profile2_initial_target_price_distance": 2.8538071066,
    "profile2_macd_price_floor": 0.0142690355
  }
}
```

Order units and exit calibration are independent. `profile_1_units=1000`
submits exactly 1,000 units, while `profile_1_exit_threshold_scale=0.75`
applies the selected 0.75 scale only to the exit engine.

Price-scale sensitivity was flat between scale factors 100 and 200 in the
discovery window because the adaptive exit family closed the trades before
the distant fixed target and the ATR stop dominated the minimum stop floor.
The recorded 142.690355 factor is therefore a normalization, not a sharply
optimized point.

## Reproduction

```bash
python -m research.oanda_rule_based.download_oos usdjpy
python -m research.oanda_rule_based.usdjpy_parameter_search
python -m research.oanda_rule_based.usdjpy_parameter_search \
  --name final_exit_risk_075_full --profiles 1 \
  --exit-threshold-scale 0.75 --end 2026-09-05
python -m research.oanda_rule_based.usdjpy_parameter_search \
  --name p2_regime_candidate_full --profiles 2 \
  --entry-json '{"profile2_require_below_ema200":true,"profile2_trend_rsi_min":40.0}' \
  --end 2026-09-05
python -m research.oanda_rule_based.usdjpy_parameter_search \
  --name combined_p1_p2_regime_full --profiles 1,2 \
  --entry-json '{"profile2_require_below_ema200":true,"profile2_trend_rsi_min":40.0}' \
  --profile1-exit-threshold-scale 0.75 \
  --profile2-exit-threshold-scale 1.0 --end 2026-09-05
```

Machine-readable results are in
`artifacts/oanda_rule_based_usdjpy/research_summary.json`; the final trade
ledgers are `artifacts/oanda_rule_based_usdjpy/final_exit_risk_075_full.csv.gz`,
`p2_regime_candidate_full.csv.gz`, and `combined_p1_p2_regime_full.csv.gz`.
