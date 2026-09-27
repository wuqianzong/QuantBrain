# P1/P2 USD/JPY parameter study

Date: 2026-09-28

## Decision

USD/JPY **Profile 1 only** is a credible historical candidate. Profile 2 is
not promoted. The selected P1 setting keeps the EUR/USD entry logic, converts
price distances to the USD/JPY volatility scale, and activates the dynamic
exit family at 0.75 times the legacy account-currency thresholds.

The candidate passed the previously untouched 2024-2026 time test. It should
enter the console disabled and collect shadow signals before practice entries
are enabled. This is evidence for one instrument-specific candidate, not
evidence that P1/P2 transfers generally across FX.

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

P2 also has a concentrated 2019 failure and is excluded from the candidate.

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

Only P1 is enabled. All omitted entry, exit, and snapshot parameters retain
the current defaults.

```json
{
  "instrument": "USD_JPY",
  "enabled_profiles": [1],
  "profile_1_units": 1333.3333333333,
  "profile_1_risk_multiplier": 0.75,
  "entries": {
    "profile1_target_price_distance": 7.1345177665,
    "profile1_minimum_stop_distance": 0.4280710660,
    "stop_atr_multiple": 1.5
  },
  "exits": {
    "profile1_initial_target_price_distance": 7.1345177665
  }
}
```

The runtime currently multiplies base units by `risk_multiplier` and also
passes the same multiplier into the exit family. Base units of 1333.3333 and
a multiplier of 0.75 therefore preserve the tested 1,000 effective units
while reproducing the tested 0.75 exit threshold. A future cleanup should
split order-size scaling from the exit threshold parameter.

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
  --exit-risk-multiplier 0.75 --end 2026-09-05
```

Machine-readable results are in
`artifacts/oanda_rule_based_usdjpy/research_summary.json`; the final trade
ledger is `artifacts/oanda_rule_based_usdjpy/final_exit_risk_075_full.csv.gz`.
