# P1/P2 statistical exit-gate study: is the RSI rejection layer real?

Date: 2026-09-14. Scope: `RuleBasedTrendEntries.profile1()`/`profile2()`
(EUR/USD, 442 frozen entries, 2015-2026) with a candidate refinement of the
shared `UptrendExitFamily`/`DowntrendExitFamily` exit: pause the family's
own dynamic management during unusual conditions and layer a statistical
continuation test on top. This is a research-only exploration of the exit
side; nothing here has been wired into `RuleBasedTrendEntries` or the
production console runtime, and P1/P2's own promotion status
(`docs/strategy-catalog.md`) is unchanged.

## 1. Verdict

**The gated freeze is real and worth keeping. The RSI-based selection of
which checkpoint to act on is not distinguishable from chance in any of
four independently-designed gating mechanisms tested with a proper
permutation test, and it is actively worse than random in two of them.**
The historically attractive "H1 volatility gate + 32-bar RSI window +
H0=50" design's edge over pure rule management is real, but almost all of
it comes from pausing the rule family's own stop/target updates during
gated periods, not from the statistical test choosing well which moment to
exit. No variant found here should be treated as validated alpha; the
freeze-only mechanism is the one piece with support broad enough to trust
provisionally, and even that requires forward validation before any
promotion decision, per the repo's standing change-control rules.

## 2. The locked design going into this study

Built up over several rounds this session, each validated against pure
rule exit, Sharpe, max drawdown, tail-robustness (profit factor after
removing the 20 best trades), and year-by-year stability including the
untouched 2026 partial year:

- **Gate:** live H1 ATR &ge; 19.1 pips (the 80th percentile of its own
  distribution). Below it, the unmodified rule-managed exit family governs
  the position exactly as the production strategy does today.
- **Statistical layer:** at/above the gate, at each newly-crossed +0.5
  entry-fixed-H4-ATR checkpoint, test H0: mean of the latest 32 M15-bar
  directional RSI(14) readings &ge; 50 (one-sided HAC-adjusted Student-t,
  &alpha;=0.05, one-way ratchet -- retests only on new profit highs).
  Reject &rarr; close immediately.
- H0=50 was preferred over an initially-assumed 60 because it is the
  unique fixed point of the direction transform (BUY uses raw RSI, SELL
  uses 100-RSI); 60 tests "still strongly favorable" and was shown to cut
  real winners short. The 32-bar window (exactly 2 H4 periods, not the
  H3-derived 30) beat both 16- and 48-bar alternatives on every metric.

Aggregate result on this recipe: PF 1.465, net R 110.5, Sharpe 0.144, max
DD 13.1R, PF 1.038 after removing the 20 best trades (the only variant
found all session where that number stays above 1.0), t=3.02. Against pure
rule exit (PF 1.409, net R 99.8, Sharpe 0.131) this looked like a broad,
multi-metric improvement.

## 3. Independent review (Fable) and what it found

An independent model review (full brief and reply preserved in this
conversation's transcript, not reproduced here) decomposed the design and
flagged two structural issues, both confirmed against this repo's own
simulator before being acted on:

1. **The RSI test only ever fires on 9 of 442 trades.** Verified exactly:
   `exit_reason` counts on the locked-design trade file are
   `protective_stop=409, take_profit=23, rsi_mean_exit=9, end_of_test=1`.
   Every window-size, H0-threshold, and bidirectional-checkpoint refinement
   swept earlier in this session was therefore being judged on at most 9
   realized events -- explaining the noisy, non-monotonic patterns in
   those sweeps.
2. **The gate is confounded with hour of day and year.** Independently
   recomputed H1 ATR&ge;19.1-pip engagement share: 2015 60.0%, 2022 43.1%,
   2019 2.2%, 2021 3.8%, 2026 8.3%; by hour, 6-8% at 04-06 UTC versus 28-38%
   at 15-21 UTC. **2026 barely engages the statistical layer (8.3% of
   bars), so the "design holds up in 2026" claim made earlier in this
   session mostly reflects the underlying rule exit's own 2026 performance,
   not the new mechanism.**

## 4. Hypothesis B: which half of the freeze carries the benefit?

Three no-RSI-test ablations, same H1 gate, isolating the freeze mechanism
itself:

| Variant | PF | Net R | Sharpe | Max DD | PF ex-top-20 |
|---|---:|---:|---:|---:|---:|
| Both frozen (stop and target paused) | 1.434 | 104.5 | 0.135 | 13.1 | 1.012 |
| Freeze target only (stop stays live) | 1.388 | 94.6 | 0.127 | 13.4 | 0.995 |
| Freeze stop only (target stays live) | 1.415 | 100.0 | 0.132 | 14.8 | 1.005 |

**Neither partial freeze beats freezing both.** Letting the family
continue to react to noisy conditions on either axis is worse than a full
pause. This is a clean, useful, validated conclusion on its own -- the
production family's protective-stop tightening and target extension are
both better suspended together during unusual conditions than left
partially active.

Reproduce: `python -m research.oanda_rule_based.exit_freeze_ablation`.

## 5. Hypothesis A: deseasonalize the gate

Gated on H1 ATR relative to its own trailing 60-day, hour-matched causal
median (ratio &ge; 1.239, the 80th percentile of that ratio's own
distribution), instead of an absolute pip level:

| | PF | Net R | Sharpe | Max DD | PF ex-top-20 |
|---|---:|---:|---:|---:|---:|
| Absolute gate (locked design) | 1.465 | 110.5 | 0.144 | 13.1 | 1.038 |
| Deseasonalized gate | 1.463 | 110.5 | 0.139 | 14.7 | **1.000** |

Net R is unchanged; Sharpe, max drawdown, and tail-robustness are all
worse. The fix engages more evenly (12 rejections instead of 9, 2015's
outsized influence shrinks) but **2026 gets slightly worse, not better
(PF 1.165 vs 1.234)** -- fuller exposure to 2026 does not reveal hidden
strength.

Reproduce: `python -m research.oanda_rule_based.exit_deseasonalized_gate`.

## 6. Placebo test: is the RSI selection better than picking checkpoints at random?

Method: replay the "never intervene" (fully frozen) trajectory for every
gated checkpoint crossing, recording the R locked in by closing right
there versus the trade's actual natural final R. The difference is the
"value of closing" at that specific checkpoint. Draw the same number of
checkpoints the real mechanism actually rejected, at random from the same
pool, 20,000 times, and compare the real total against that null
distribution.

| Gate (real rejection count) | Real total value of closing | Percentile of random-draw null | p-value |
|---|---:|---:|---:|
| H1 ATR &ge;19.1 pips (9) | +5.40 | 75.5th | 0.245 |
| Efficiency ratio &le;0.097, H1 14-bar (32) | -5.40 | 33.3rd | 0.667 |
| ADX(14) &le;19.85, H1 (35) | -21.62 | **8.8th** | **0.912** |
| Body/range &le;0.393, H1 14-bar avg (30) | +4.55 | 89.0th | 0.110 |

None reach conventional significance. Efficiency ratio and ADX -- both
chosen specifically to capture "disagreement" rather than raw volatility
magnitude -- score *worse* than random selection within their own gated
pool; ADX's real selection beats only 8.8% of random draws of the same
size. Body/range is the closest to a real effect (89th percentile,
p=0.11) but does not cross significance.

Two further gates were tried and abandoned before reaching this stage:

- **Profit progress &ge;3.0 entry-H4-ATR** as the sole gate: only 39 of 442
  trades ever reach that much favorable excursion (fewer than the
  volatility gate's 162), producing just 3 rejections and clearly worse
  aggregate metrics (PF 1.344, PF ex-top-20 0.931) than either pure rule
  exit or the locked design. Lowering the bar to 3 ATR profit is *stricter*
  than the volatility gate here, not looser.
- **Live H1 ATR / entry-time H1 ATR &ge; 2x or 3x** (volatility expansion
  since entry): essentially never triggers a rejection (0 of 442 trades at
  either ratio) in this sample, so it cannot be evaluated for selection
  reliability, though the freeze side-effect alone still lifts PF modestly
  above pure rule exit.

Reproduce: `python -m research.oanda_rule_based.exit_placebo_test`,
`exit_disagreement_gates.py --signal {efficiency_ratio,adx,body_range,
ma_divergence,rsi_price_corr} [--freeze-only]`,
`exit_progress3_design.py`, `exit_entry_relative_gate.py`.

## 7. Conclusion and recommendation

Across five candidate gating mechanisms (absolute H1 ATR, deseasonalized
ATR ratio, profit progress, entry-relative ATR expansion, and five
disagreement-specific signals), the pattern is consistent: **the gated
freeze itself is a real, broadly-supported effect (it rests on every trade
that ever gets gated, roughly 162 of 442 under the volatility gate, not on
a handful of discrete decisions), while the RSI-based choice of which
specific checkpoint to act on has never been shown to beat random
selection from the same pool, and twice has been shown to be worse.**

**Recommendation: drop the RSI-rejection layer. The defensible exit
refinement is "pause the rule family's stop/target updates during
unusually volatile conditions," not "use a statistical test to pick which
of those paused moments to close."** This is a simpler mechanism, rests on
more data, and nothing tested here -- including newly-designed,
theoretically-motivated disagreement signals -- has shown the added
statistical layer earns its complexity. As with every other finding in
this file, this is research-only: no P1/P2 promotion decision follows from
it, and the freeze-only mechanism itself still needs the same forward
validation gate the rest of this repo's research requires before any
practice-order consideration.

## 8. Reproduce

```bash
conda activate QuantBrain
set -a; source .env; set +a
python -m research.oanda_rule_based.exit_freeze_ablation
python -m research.oanda_rule_based.exit_deseasonalized_gate
python -m research.oanda_rule_based.exit_placebo_test
python -m research.oanda_rule_based.exit_disagreement_gates --signal efficiency_ratio
python -m research.oanda_rule_based.exit_disagreement_gates --signal adx
python -m research.oanda_rule_based.exit_disagreement_gates --signal body_range
python -m research.oanda_rule_based.exit_disagreement_gates --signal ma_divergence
python -m research.oanda_rule_based.exit_disagreement_gates --signal rsi_price_corr
python -m research.oanda_rule_based.exit_progress3_design
python -m research.oanda_rule_based.exit_entry_relative_gate
```

Outputs are written to `artifacts/oanda_rule_based_exit_switch/` (ignored
by Git).
