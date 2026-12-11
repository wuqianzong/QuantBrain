# Can a static condition replace the H4 DI[-2] gate?

Date: 2026-12-07. Status: research screen, negative result.

## Decision

**No static replacement improves EUR/USD P1/P2 across the protocol windows.**
Sixteen alternatives were substituted for the DI sign and replayed with the
full entry and exit machinery. None beats the baseline on net R and drawdown
in discovery, validation and untouched together. The candidates that improve
one window give it back in another.

The baseline's dominance is not a close call: it has the best or near-best
validation result (+30.04R, R/DD 2.36) and a solid untouched result
(+22.39R, R/DD 2.31). Only dropping the gate entirely beats it in the
untouched window (+38.87R), and that variant loses more than 20R in
discovery. That is the DI-decay pattern again, not a replacement.

## 1. Method

Each candidate is a pair of per-bar boolean gates: `long` admits a P1 entry,
`short` admits a P2 entry. One is substituted for the production DI[-2] sign.
The no-DI entry decision, stop, target and exit family are unchanged.

The DI series is shifted by one H4 bar so that the `baseline_di` gate uses
DI[-2], matching production. The reproduction check confirms it: 226 / 118 / 98
trades and +46.37 / +30.04 / +22.39R, identical to the frozen baseline.

OR means "either filter confirms the signal direction"; AND means both must
agree.

## 2. Net R by gate and window

| Gate | Discovery | Validation | Untouched |
|---|---:|---:|---:|
| **baseline DI[-2]** | **46.37** | **30.04** | **22.39** |
| no gate | 25.71 | 30.28 | 38.87 |
| rsi50 | 32.92 | 17.05 | 8.63 |
| macd0 | 23.72 | -1.80 | 21.68 |
| ema200 | 13.16 | -2.26 | 12.69 |
| ema50_200 | 20.27 | 5.46 | 10.56 |
| lwa240 | 11.82 | -2.59 | 17.13 |
| di_adx20 | **50.93** | 5.64 | 19.13 |
| di_slope | 35.22 | 18.14 | 27.11 |
| di_and_ema200 | 18.08 | 13.96 | 24.01 |
| di_and_macd | 17.98 | 9.50 | 21.15 |
| di_and_rsi50 | 31.46 | 22.51 | 22.92 |
| di_or_ema200 | 50.53 | 8.89 | 12.52 |
| di_or_macd | 50.20 | 19.31 | 21.96 |
| di_or_rsi50 | 52.65 | 28.05 | 5.80 |
| di_or_rsi50_or_ema | 52.92 | 20.26 | 4.34 |
| adx20_di_and_ema | 27.76 | 4.01 | 18.07 |

## 3. R/DD by gate and window

| Gate | Discovery | Validation | Untouched |
|---|---:|---:|---:|
| **baseline DI[-2]** | 3.59 | 2.36 | 2.31 |
| no gate | 1.73 | 3.10 | 4.48 |
| rsi50 | 3.78 | 1.41 | 0.83 |
| di_adx20 | 3.66 | 0.56 | 2.29 |
| di_slope | 2.39 | 1.45 | 2.88 |
| di_and_rsi50 | 2.91 | 2.27 | 2.81 |
| di_or_macd | 4.67 | 1.02 | 2.71 |
| di_or_rsi50 | 4.89 | 1.99 | 0.55 |

## 4. Reading

- **`di_adx20`** is the best discovery variant (+50.93R) and the worst
  out-of-sample (+5.64R validation). It is a discovery artefact.
- **`di_or_macd`** improves discovery and matched untouched, but gives back
  11R in validation.
- **`di_slope`** is the most balanced non-baseline row (+35.22 / +18.14 /
  +27.11, R/DD 2.39 / 1.45 / 2.88), but it is still below baseline in two
  windows and has lower discovery R/DD.
- **`di_and_rsi50`** is the closest in validation (+22.51R, R/DD 2.27) but
  loses 15R in discovery.
- The pure trend filters (`ema200`, `ema50_200`, `lwa240`, `macd0`, `rsi50`)
  are all materially worse. The DI sign is doing something the simple trend
  filters do not.
- **No gate** confirms the decay story: it is the best untouched variant
  (+38.87R) and the worst discovery variant (+25.71R). That argues for a
  time-varying gate, not a different static one.

## 5. Recommendation

1. Keep the DI[-2] gate. No static replacement is robust.
2. If the gate is revisited, the defensible direction is a **regime-conditional
   or time-varying** rule (for example, trailing-edge aware), tested
   walk-forward, not another static indicator.
3. The candidates worth a second look are `di_slope` and `di_and_rsi50`, both
   for stability rather than raw return. Neither should be promoted from this
   screen.

## Reproduction

```
python3 -m research.oanda_rule_based.di_gate_replacement_study --jobs 8
```

Artifacts: `artifacts/oanda_rule_based/di_gate/gate_replacement.csv` and
`gate_replacement.json`.

## 6. Can the DI slope recover blocked trades?

`di_slope` in the screen above is `DI sign AND slope agrees`, a *stricter*
gate. It admits 193/100/81 trades against the baseline's 226/118/98, so it
cannot save blocked trades — it drops them. It improves only the untouched
window (+27.11R vs +22.39R), and loses in discovery and validation.

The opposite direction was also tested: admit a blocked trade when the DI
spread slope turns toward the signal (OR), with optional slope-magnitude
thresholds.

| Variant | Trades D/V/U | Net R D/V/U | Incremental net R D/V/U |
|---|---|---|---|
| baseline DI[-2] | 226/118/98 | +46.37/+30.04/+22.39 | — |
| `di_or_slope` | 324/153/130 | +26.81/+26.66/+21.31 | -19.02/+5.86/-2.15 |
| `di_or_slope_0.5` | 316/153/129 | +31.75/+29.43/+23.86 | -13.37/+8.60/-1.26 |
| `di_or_slope_1.0` | 310/153/128 | +40.92/+27.53/+21.67 | -7.98/+7.06/-4.61 |
| `slope_only` | 296/145/118 | +1.14/+15.83/+19.50 | -20.81/+4.42/-1.74 |

The OR variants add 147-169 trades in discovery, 74-81 in validation and
58-63 in untouched. Those added trades are **net negative in discovery and
untouched** for every variant, and only modestly positive in validation. The
baseline beats every OR variant on net R in all three windows; the tightest
one (`di_or_slope_1.0`) still gives up 5.5R in discovery and 2.5R in
validation.

Slope does not identify the blocked trades that are worth saving. The DI
rejection remains mostly justified even while the spread is improving.
