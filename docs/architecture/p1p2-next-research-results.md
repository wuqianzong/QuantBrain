# P1/P2 entry and exit research: execution results

Date: 2026-09-17. Research only; no production strategy or broker orders changed.

## Main finding

Simplifying entry timing can produce substantially more trades while retaining
the profit captured during the incumbent's largest winning trade windows.
However, the attractive fixed-unit result hides materially higher drawdown
under equal initial-risk sizing. There is no basis yet to call the aggressive
candidate a reliably superior replacement.

The more conservative candidate removes only M5 MACD alignment from entry
and evaluates the existing exit families at completed M15 boundaries. It has
a better historical profit/drawdown balance, but adds very little frequency.
Both are research candidates, not validated alpha.

## What was actually executed

Implemented a shared-bar simulator, independent equity reconstruction,
execution-invariant tests, paired calendar-block uncertainty estimates,
cost/carry scenarios, timing sensitivities, and portfolio diagnostics.
All trade decisions remain causal, and all quantities below refer to EUR/USD.
Completed **98 dataset/policy replays across 30 named configurations**, including
controls and sensitivities. The complete inventory is in
`artifacts/p1p2_next_research/trial_registry.json`.

The historical reproduction arms match stored trade entries and every trade's
dollar P&L exactly:

| Reproduction | Trades | Net USD |
|---|---:|---:|
| Baseline 2015–2018 | 152 | 67.830061 |
| Baseline 2019–2026 | 290 | 350.056066 |
| Original 0.5R roll, 2019–2026 | 474 | 330.569009 |

The execution-adjusted benchmark uses next-available-bar-open market fills,
bid-triggered short limits, limit-price protection, stop-first ambiguous bars,
gap-aware stops, and explicit H4 boundary bookkeeping. The default short-limit
trigger convention follows the [OANDA order definitions](https://developer.oanda.com/rest-live-v20/order-df/).
This produces 441 baseline trades and $398.76, rather than the historical
442-trade / $417.89 result. All subsequent candidate comparisons use the same
adjusted execution model.

M5 mark-to-market equity includes liquidation spread/slippage and starts at
zero. Drawdown is not inferred from cumulative trade R. Both historical eras
are reused development data; 2026 is not being relabelled an untouched test.

## The two candidate specifications

**Conservative: `relax_m5_clock15`.** Preserve the full H4 regime, RSI gates,
M5 recent-trend condition, and M15 entry conditions. Remove only the M5 MACD
state requirement. Evaluate the original exit-family decisions at completed
M15 boundaries. Existing protective stops and targets remain active intrabar.
P2 maximum-profit/loss tracking continues on every M5 observation.

**Higher frequency: `m15_core_clock15`.** Preserve the original H4 context,
RSI gates, entry stops, P2 market/limit selection, and frequency control.
Replace the lower-timeframe entry conjunction with:

- Long: completed M15 MACD above its signal, and M15 MA(5) above SMA(25).
- Short: both inequalities reversed.
- Use the same M15 exit-decision schedule described above.

The underlying indicator definitions retain the repository's legacy contract;
this is not a switch to a different MACD implementation. Entry eligibility is
still evaluated on each completed M5 bar with only completed M15/H4 inputs.

## Fixed 1,000-unit results

2015-04 through 2026-09-03, historical bid/ask spread and 0.1 pip slippage per
side, before financing. Dollars are economic results for this quantity, not
portfolio percentage returns.

| Policy | Trades | Net USD | M5 MTM max DD, USD | Baseline top-window profit retained |
|---|---:|---:|---:|---:|
| Adjusted baseline | 441 | 398.76 | 82.71 | 100.0% |
| Broader M15 entry only | 547 | 455.82 | 86.63 | 100.2% |
| M15 exit clock only | 440 | 408.37 | 73.03 | 98.6% |
| Broader M15 entry + M15 exit clock | 547 | 495.92 | 82.81 | 99.3% |
| Conservative entry change + M15 exit clock | 445 | 423.42 | 70.85 | 98.4% |

The aggressive combination adds 24.0% more completed trades and 24.4% more
net USD. The conservative combination adds 6.2% net USD, reduces full-period
dollar drawdown 14.3%, and increases trades only 0.9%.

Tail retention here has a precise, limited definition: freeze each era's top
5% of baseline trades by dollar P&L, then measure candidate equity changes
during those same holding windows. It is a common-window diagnostic, not
proof that identical independent trend episodes survived, and not the old
PF-ex-top-20-tickets metric. All three entry/exit combinations have positive
and negative displaced opportunities; none simply appends free profits.

![Historical equity comparison](../../artifacts/p1p2_next_research/confirm/candidate_equity.png)

## The sizing check changes the interpretation

Reconstructed every M5 equity observation directly from bid/ask closes and
the trade ledgers. At 1,000 units this matches simulator equity within
$3.2e-13. Then sized each trade to $1 initial stop risk, while retaining the
legacy family's **virtual 1,000-unit profit inputs** so position sizing cannot
silently change its currency-based decision thresholds.

| Policy | Net per $1 initial risk | M5 max DD per $1 initial risk |
|---|---:|---:|
| Baseline | 95.64 | 15.51 |
| Higher-frequency combination | 108.34 | 23.19 |
| Conservative combination | 100.02 | 15.72 |

The aggressive candidate's normalized return rises 13.3%, but its drawdown
rises 49.6%. Its net/drawdown ratio is worse. This disqualifies the claim that
it achieved a clean, risk-neutral profitability improvement.

The full-period fixed-unit drawdown also masks an era shift:

| Era | Baseline net / DD, USD | Aggressive net / DD, USD | Conservative net / DD, USD |
|---|---:|---:|---:|
| 2015–2018 | 63.46 / 82.71 | 63.97 / 64.26 | 75.69 / 70.85 |
| 2019–2026 | 335.30 / 52.45 | 431.95 / 82.81 | 347.72 / 53.00 |

The aggressive candidate is especially stronger in 2022–2024, but weaker in
several other years. Equal sizing and full chronological charts matter more
than a single combined statistic.

## Costs, timing, and uncertainty

| Slippage per side | Baseline net USD | Aggressive candidate net USD |
|---|---:|---:|
| 0.1 pip | 398.76 | 495.92 |
| 0.3 pip | 399.88 | 486.18 |
| 0.5 pip | 382.10 | 469.59 |

These are full replays. Slippage changes the currency-profit inputs to the
exit families, so path changes can offset transaction costs; the slight
baseline improvement at 0.3 pip is not evidence that paying more is helpful.
As an additional conservative fixed-path check, subtracting 0.08 USD per
completed ticket for an extra 0.4 pip on both sides gives approximately
$363.48 baseline versus $452.16 aggressive candidate.

At a hypothetical adverse 3% annual carry charge on notional exposure,
baseline/candidate net becomes $294.53/$361.25. At 6% it becomes
$190.31/$226.57. These are explicitly **stress scenarios**, not reconstructed
historical OANDA financing. The candidate holds more exposure, so financing
reduces its advantage.

Moving the aggressive exit clock five or ten minutes away from the completed
M15 boundary lowers total net profit to $427.22 or $430.36, and raises dollar
drawdown to $97.10 or $91.03. A 30-minute clock yields $495.86 with $83.45
drawdown. Do not replace the nominated clock with the best sensitivity result.
The phase dependence is evidence of fragility that forward work must resolve.

Paired 60-calendar-day block bootstrap, unadjusted for research selection:

- Aggressive candidate: incremental $97.16; 95% interval approximately
  **−$93.61 to +$288.08**.
- Conservative candidate: incremental $24.66; interval approximately
  **−$35.61 to +$95.87**.

Neither excludes no improvement. These post-selection intervals do not
establish superiority; accounting for all current and earlier trials would
make claims more conservative, not stronger. The [Deflated Sharpe Ratio
paper](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf) explains the
general selection problem. Repeated reuse of these years cannot create an
untouched confirmation set.

## What failed or did not justify further complexity

- Original rolling loses $68.67 relative to the original baseline in the
  early era; more ticket count is not a reliable improvement.
- Virtual resets reduce transaction costs but do not fix early-era losses.
- Refreshing only protection is almost inert.
- Renewed-signal same-H4 re-entry adds essentially no frequency.
- Stale P2 order cancellation helps early, hurts recent; insufficient support.
- Generic H4-trend/M15 breakout and pullback replacement engines lose money
  with both the legacy exits and the homogeneous H4 ATR exit.
- Replacing original exits with the simple ATR exit loses substantial profit.
- Continuing every baseline trade for 12 subsequent H4 boundaries has negative
  average incremental price P&L in both eras, including the originally >1R
  winners. This is descriptive, excludes carry, and does not prove every
  selective runner policy fails; it does not justify a broad slower-exit sleeve.

## Limited-allocation portfolio diagnostic

One 80/20 risk-budget allocation was evaluated: 80% to the conservative
candidate and 20% to the broader candidate. Each sleeve keeps separate
virtual management state. Total simultaneous **initial** risk allocations
sum to at most the baseline budget; no credit is granted for unrealized gains.
Legacy stop loosening and gaps can still exceed initial-risk estimates.

At $1 combined initial-risk budget, net rises from 95.64 to 101.68 and maximum
drawdown rises from 15.51 to 16.90. Early-era net improves marginally and its
drawdown falls; recent-era drawdown rises from 14.84 to 16.90. The incremental
60-day bootstrap interval is approximately −8.16 to +21.37 risk dollars.

Distinct entry timestamps rise from 441 to 838 across the two sleeves, but
these are correlated admissions at unequal sizes—not 838 independent trend
opportunities. A preliminary 75/25 blend of the original baseline and broader
entry-only engine was also inspected and did not remove the trade-off. Neither
portfolio is promoted. A live implementation would require tested virtual-leg
accounting and an aggregate execution adapter for the account's netting mode.

## Volatility-conditioned entry follow-up

Tested a single nominated switch: use broader M15 entry timing when completed
H4 ATR is at least 20 pips; otherwise use the conservative entry rule. Keep
the M15 exit clock. The 20-pip anchor is P1's existing 30-pip stop floor divided
by its 1.5 ATR multiplier. Applying that anchor to P2 as well is a research
hypothesis, not a mathematical consequence of P2's stop formula. The 18- and
22-pip settings were registered as sensitivities, not competing optima.

| H4 ATR switch | Trades | Net USD | M5 max DD, USD |
|---|---:|---:|---:|
| 18 pips | 539 | 504.76 | 82.81 |
| **20 pips, nominated** | **535** | **511.98** | **82.81** |
| 22 pips | 527 | 513.99 | 81.02 |

This gives a more stable neighborhood than changing the exit clock's phase,
and retains 99.3% of baseline top-window profit. But at constant initial risk,
the nominated version makes 113.96 with 23.15 drawdown, versus baseline
95.64/15.51. The normalized drawdown remains about 49% worse. It is an
interesting higher-return/higher-risk lead, not the requested clean robustness
solution. The threshold was proposed after inspecting earlier results, so
these results remain explicitly exploratory.

## Reproduction and artifacts

Primary source modules:

- `research/oanda_rule_based/next_research.py`: shared replay, legacy parity,
  execution-adjusted arms, mark-to-market equity, signal tape.
- `next_research_structure.py`: entry simplifications, exit clocks, and
  registered sensitivities.
- `next_research_analysis.py`: carry scenarios, tail windows, paired blocks,
  yearly results, added/displaced entry attribution, and extreme months.
- `next_research_risk.py`: independent equity reconstruction and constant-risk
  sizing audit.
- `next_research_portfolio.py`, `next_research_post_exit.py`, and
  `next_research_plot.py`: bounded follow-up diagnostics.

Example commands from repository root:

```bash
python -m research.oanda_rule_based.next_research eurusd_2015_2019 --tag screen_repro
python -m research.oanda_rule_based.next_research_structure eurusd_2019_2026 \
  --tag confirm_repro --names baseline m15_core clock15 m15_core_clock15 relax_m5_clock15
python -m research.oanda_rule_based.next_research_structure eurusd_2019_2026 \
  --tag stress_repro --slippage .5 --names baseline m15_core_clock15
python -m research.oanda_rule_based.next_research_structure eurusd_2019_2026 \
  --tag final_repro --expire-markets --names baseline relax_m5_clock15 m15_core_clock15
python -m research.oanda_rule_based.next_research_analysis --tag confirm
python -m research.oanda_rule_based.next_research_risk --tag confirm
python -m unittest tests.test_rule_based_trend tests.test_p1p2_research_execution -q
```

Repeat replay commands for `eurusd_2015_2019` and `eurusd_2019_2026` to obtain
both eras. Use new output tags rather than overwrite the recorded experiments.
The `confirm` tag denotes an internal finalist replay, **not statistical
confirmation or out-of-sample validation**.

Full artifacts are under `artifacts/p1p2_next_research/`: immutable input
hashes, per-run specifications/source hashes, archived screen sources, every
trade, M5/daily equity, signal tapes, cost stresses, and diagnostic CSV/JSONs.
The 23 relevant unit tests passed, including ten new research-invariant
tests. The original reproduction tests passed exactly on all three ledgers.

## Remaining limitations

M5 OHLC cannot resolve tick-level fill chronology. Stop-first treatment is
conservative when both barriers are touched, but does not make the simulator
tick-accurate. Higher slippage scenarios are not an exact historical execution
model. Actual historical financing remains unavailable in this analysis.

The primary tables above retain their original execution specifications for
reproducibility. A subsequent gap audit identified one market entry in each
of the baseline and conservative recent-era ledgers, and one in the aggressive
early-era ledger, queued across missing quotes. Added a five-minute market-
intent expiry and reran the policies causally (`risk_consistent` output tag).
The baseline and conservative dollar totals remain $398.76 and $423.42;
the aggressive version becomes 546 trades / $499.63 / $82.81 drawdown.
The baseline and conservative constant-risk net totals become 95.53 and 99.91;
their normalized maximum drawdowns become 15.51 and 15.83. Thus the gap check
does not change the decision. Use `--expire-markets` for subsequent research.

Also tested dimensionally consistent exit-profit normalization. The previous
4.25-dollar reference risk was retained, but all management profit—including
P2 peak tracking—was converted together, with `exit_threshold_scale=1`. This
avoids mixing raw and normalized profit in P2's discount calculation. At
1,000 economic units, the normalized versions produce:

| Entry/clock | Consistent-profit net / DD, USD | Same policy without normalization |
|---|---:|---:|
| Original entry / M5 | 371.99 / 88.45 | 398.76 / 82.71 |
| Conservative entry / M15 | 380.60 / 81.74 | 423.42 / 70.85 |
| Broader entry / M15 | 427.01 / 95.19 | 499.63 / 82.81 |

All three lose economic ground. A cleaner unit convention is not evidence
of a better trading rule. Keep sizing independence in the economic layer;
do not introduce this normalization as a profitability improvement.

The immediate useful result is a reproducible research engine and a clearer
trade-off frontier. The aggressive candidate has more activity and preserves
baseline tail windows, but fails the equal-risk robustness check. The
conservative candidate is the lower-risk research lead, with modest economic
improvement and little additional frequency. Neither warrants changing live
orders from this reused historical evidence alone.
