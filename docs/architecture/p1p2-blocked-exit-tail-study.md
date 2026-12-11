# DI-blocked trades: can the exit leg carry the strategy?

Date: 2026-12-07. Status: research result, negative.

## Decision

**No.** The entry leg has already failed (no reliable discriminator). This
study tests the exit leg, and it also fails: no exit variant raises the payoff
ratio enough to turn the blocked cohort positive.

At a 29.0% win rate the break-even payoff is **(1 - p) / p = 2.45**. The
production exit delivers 2.34. The best modified exit reaches 2.38. The gap is
small, but every variant that adds tail also gives back part of the average win,
so the payoff does not clear the bar.

## 1. The identity

Trend-following expectancy is `E = p*W - (1-p)*L`. With `p` fixed near 29%,
profit requires either a higher `p` (entry discrimination, already screened and
failed) or a payoff `W/L` above 2.45. Every exit test below is an attempt to
raise `W/L`.

## 2. Results on the DI-blocked cohort

| Variant | n | Win | Avg win | Avg loss | Payoff | Mean R | Total R |
|---|---:|---:|---:|---:|---:|---:|---:|
| Production exit | 424 | 29.0% | +1.94R | -0.83R | 2.34 | -0.025 | -10.6 |
| Ignore take-profit | 424 | 28.8% | +1.96R | -0.83R | 2.36 | -0.027 | -11.3 |
| Ignore TP + 3-ATR trail | 424 | 29.0% | +1.97R | -0.82R | 2.38 | -0.015 | -6.4 |
| Ignore TP + 2-ATR trail | 426 | 30.0% | +1.83R | -0.80R | 2.29 | -0.009 | -3.6 |
| Production + 3-ATR trail | 424 | 29.0% | +1.94R | -0.82R | 2.35 | -0.024 | -10.2 |

By window, the best variant (`ignore_tp_trail2`) is -17.6R in discovery,
+6.4R in validation and +7.6R in untouched — still negative over the full
period.

## 3. Why the tail cannot be extended enough

- Disabling the fixed take-profit raises the average win by only 0.02R, because
  the exit family closes most positions before the fixed target anyway.
- Adding a trailing stop cuts the left tail slightly but also cuts the right
  tail: the average win falls to 1.83R under the 2-ATR trail.
- The net payoff moves from 2.34 to 2.29-2.38. The break-even at a 29% win rate
  is 2.45. The structural truncation is in the exit family itself, not in the
  fixed target.

## 4. Conclusion

Neither leg of the trend-following identity can be established for the blocked
cohort with the information and machinery tested:

- **Entry**: no static condition, dynamic confirmation, cross-pair, cross-asset
  or positioning signal survived the confound and out-of-sample checks.
- **Exit**: no take-profit, trailing or combination variant raised the payoff
  above the 2.45 break-even.

The blocked cohort is therefore not a viable strategy. The DI gate should stay.

## 5. What would have to be true

A different result would require one of:

1. a genuinely new entry discriminator with out-of-sample lift (not another
   transformation of the same price series);
2. an exit design that holds the 3R+ trades to 4-6R without giving back the
   average win — for example a fundamentally different trend exit rather than
   the production family;
3. a different instrument or regime where the base rate is higher.

None of these is established. The honest reading of the evidence is that the
blocked cohort is near-break-even noise, and the DI gate is doing its job.

## Reproduction

```
python3 -m research.oanda_rule_based.blocked_exit_tail_study --jobs 5
```

Artifacts: `artifacts/oanda_rule_based/blocked_tail/`.
