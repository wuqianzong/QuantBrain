# P1/P2: more opportunities and better trend capture

Date: 2026-09-16. Status: research plan, not a validated strategy change.
Production strategy, orders, and promotion status are unchanged.

Execution update (2026-09-17): experiments and subsequent plan revisions are
recorded in [the research results](p1p2-next-research-results.md). Historical
profit improvements were found, but the larger-frequency variants fail the
constant-initial-risk drawdown check. See the results before executing more
variants or treating the original priorities as still untested.

## Scope clarification

The user explicitly permits any automatically executable method. Past work is
background evidence, not a requirement to preserve the P1/P2 architecture.
The plan therefore has two tracks: improve the incumbent, and build bounded
challengers that may replace its entry engine, exit engine, or both. Existing
failures constrain claims about tested recipes, not all methods in a category.

## Decision

Prioritize **entry admission and recovery of interrupted trends**, with exit
changes that preserve useful position history. The central hypothesis is that
P1/P2 misses opportunities because its execution and state-management rules
are too restrictive or forgetful, not because it needs another oscillator.

Test these mechanisms separately before combining them:

1. Decompose rolling into additional turnover versus useful management resets.
2. Admit additional entries by relaxing one redundant timing requirement.
3. Re-enter a continuing trend after a protective exit, with a genuine new trigger.
4. Recover capacity tied up by stale, unfilled P2 orders.
5. Investigate a small, slower exit sleeve only if post-exit paths justify it.
6. Challenge the entire entry/exit design with two simple, causal trend-entry
   engines and a consistent volatility-based exit, specified in package E.

More tickets are not the objective function. More profitable opportunities,
after costs and at comparable portfolio risk, are. A result that increases
trade count but lowers expected net return does not meet the ultimate goal.

## What the evidence supports, and what it does not

Read together:

- `p1p2-exit-veto-and-frequency-study.md`
- `p1p2-statistical-exit-gate-study.md`
- `p1p2-exit-overlay-study.md`
- production entries/exits and the roll/review replay scripts.

Keep the original exit families as the benchmark. Repeated early-close,
stop-tightening, and RSI-veto attempts have not established an improvement.
Do not reopen blind stacking, oscillator vetoes, or simple cross-pair scaling.
The earlier volatility-freeze finding and later non-trending-state freeze
failures concern different interventions; neither is a universal verdict
about all exit delays. Neither warrants further parameter fishing now.

Two claims in the summary need narrower interpretations:

- Failure to find significant entry features in 442 selected trades, with
  only 20 top-winner labels, does not prove that entry information has no
  value. It especially does not test opportunities rejected by the entry rules.
- Similar counts of >3R trades and PF excluding the best 20 do not establish
  preservation of the same trends when trade counts and risk denominators
  change. Failure to reject a profit difference is not proof of equivalence.

I recomputed these totals from the stored ledgers, without rerunning replay:

| 2019–2026, 1,000 units | Baseline | Roll, band 0.5R |
|---|---:|---:|
| Tickets | 290 | 474 |
| Net USD, before financing | 350.06 | 330.57 |
| Sum of trade-specific R | 75.31 | 72.77 |
| Roll exits | 0 | 179 |
| Total holding hours | 17,806.58 | 17,048.75 |

The 179 roll exits account numerically for almost all the 184 extra tickets.
This is not yet a count of independent new opportunities. Dollar profit falls
5.6%. Because each reopened ticket obtains a new initial-risk denominator,
summed R is not a segmentation-invariant economic comparison.

The code also shows:

- Roll resets entry price, H4 age, protection, and P2 profit tracking.
- Despite a market-only comment, the roll branch accepts LIMIT decisions and
  closes the incumbent before the replacement necessarily fills.
- The review harness PF is calculated from dollars; its drawdown is calculated
  from cumulative trade R, only at exits. These measure different objects.
- Exit thresholds depend on account-currency profit and `exit_threshold_scale`.
  At 1,000 EUR/USD units and multiplier 1 they correspond to fixed pip levels;
  that equivalence does not automatically survive a position-size change.
- `SellProfitTrack.discount()` explicitly mixes raw currency profit with
  normalized maximum profit. Do not assume setting the multiplier to initial
  risk creates a consistent R-normalized exit engine.

Sources of the ledger totals: `artifacts/oanda_rule_based_fable_review/` and
`artifacts/oanda_rule_based_exit_switch/roll_eurusd_2019_2026_band0.5.csv.gz`.

## Work package A — establish an economic and causal benchmark

**Run first.** Owner: replay/measurement agent. Other agents may design their
experiments concurrently, but should not rank candidates until A is complete.

1. Reproduce both historical baselines and the 0.5R roll ledger exactly. Save
   code revision, dirty-file hashes, data hashes, configuration, time ranges,
   and commands. Reconcile discrepancies before interpreting improvements.
2. Keep an unchanged historical reproduction mode and a separately labelled
   execution-corrected mode. All candidates must be compared with the baseline
   under the same mode. Do not quietly change the benchmark.
3. Audit signal availability and fill time. A decision using a completed M5
   close cannot transact earlier in that bar. Record decision time separately
   from bar-open timestamps; test next available quote/open execution.
4. Audit sell-limit triggers: the scripts test ask highs and use ask opens,
   while OANDA's default short-order trigger is bid. Check the actual adapter
   configuration, limit-price guarantees, gap handling, and fill/stop ordering.
   Use conservative bounds where M5 OHLC cannot resolve intrabar chronology.
5. Include observed bid/ask spread, slippage, and financing. If historical
   financing is unavailable, show explicitly labelled adverse carry scenarios
   and break-even carry; do not backfill today's rates as historical fact.
6. Produce M5 executable mark-to-market USD equity, initialized at zero, and
   daily equity changes. Include unrealized losses, financing, initial losses
   before the first equity peak, and pending-order exposure. Use this equity
   for drawdown and daily-return statistics. Avoid trade-level t-statistics
   as the primary inference for related tickets.
7. Freeze a signal tape independent of portfolio occupancy: every eligible
   signal, order type, failed entry predicates, occupancy block reason,
   latest completed feature timestamps, and currently active exit state.
   Record both persistent eligibility and false-to-true signal transitions.

Preserve fixed 1,000-unit economics initially. Any later risk-sized experiment
must separate economic position size from the legacy exit engine's reference
profit units. Verify size invariance before interpreting sizing as alpha.

The official [OANDA order definitions](https://developer.oanda.com/rest-live-v20/order-df/)
specify the default bid/ask trigger convention. This audit is necessary before
treating the P2 limit-fill subgroup as evidence for an entry improvement.

**Deliver:** reproduction report, corrected-baseline report, signal tape,
daily/M5 equity, immutable experiment manifest, and execution invariants.

## Work package B — find what rolling actually changes

Owner: position-lifecycle agent. Start with the existing 0.5R band; do not
optimize its width before understanding its mechanism.

Use the same eligible same-profile market-signal events for a diagnostic
comparison, then run complete policy replays to capture changed occupancy:

| Arm | Intervention | Question |
|---|---|---|
| B0 | Original hold | Benchmark |
| B1 | Existing actual close/reopen | Reproduce claimed roll effect |
| B2 | Accounting split only; retain every management state | How much is reporting/turnover? |
| B3 | Refresh stop/target from fresh signal; retain anchor, age, P2 track | Does refreshed protection help? |
| B4 | Virtual full management reset; retain actual broker position and cash ledger | Can management explain the result without a round trip? |

B2 must equal baseline before deliberately charged round-trip costs, with
identical future exits; failure is a harness error. B4 must maintain separate
actual cost basis and virtual management anchor/profit/age/track. Never book
fictitious realized P&L or replace the economic risk denominator. Check
next-bar management/protection equivalence against B1 under zero incremental
transaction costs before comparing real costs. An actual round trip is the
same directional exposure immediately afterward, but costs money and resets
management: this is the mechanism we need to identify.

Report MARKET and LIMIT replacements separately. For LIMIT replacement,
measure time flat, unfilled replacements, and lost subsequent moves. Do not
claim a keep-old-until-fill policy has atomic execution or one-slot safety
without modelling how broker fills and closes are sequenced.

Only if a useful mechanism survives, test 0.25/0.5/0.75R as a stability check
and one history-aware variant: 0.5R band plus lifetime MFE below 1R, with MFE
retained across resets. This distinguishes never-started positions from
former winners that have pulled back. These are hypothesis parameters, not
first-principles estimates. Prefer a broad plateau; reject a lone best band.

**Kill rule:** more tickets alone, or gains explained by R re-denomination,
do not advance. A virtual reset can advance without increasing ticket count
if it improves net economics and tail capture.

## Work package C — add genuine entries

Owner: entry agent. Keep exits, original stop distances, and one-position
capacity unchanged. Run these three candidates independently.

**C1: relax the M5 MACD alignment clause only.** `_identify_entry()` currently
requires both M5 and M15 MACD state alignment, recent trend, M15 SMA slope,
histogram slope, MACD versus signal, and fast/slow MA alignment. Keep every
other condition, including H4 context and RSI gates. Remove only the M5 MACD
state requirement, for both directions under the same rule. This tests whether
a fast timing clause discards useful continuation entries. Do not simultaneously
widen RSI bands or weaken H4 trend requirements.

Measure added signals, admitted signals, displaced baseline trades, and full
portfolio P&L. Shadow replay of rejected signals is diagnostic only: overlapping
shadow trades cannot be summed into an executable portfolio.

**C2: signal-reset re-entry after a protective exit.** Keep original entries.
Permit one additional same-profile entry within the exit's H4 bar only after
the full entry predicate is observed false on a completed M5 bar and later
true again. Never re-enter on the exit bar; preserve all other entry gates.
Limit to one extra attempt per profile per H4 bar. Compare with the existing
`reenter_same_h4` ablation, which merely lifts the exit cooldown; reuse any
completed results before commissioning duplicate runs.

Hypothesis: the family sometimes exits a pullback before the broader trend
resumes. Recovery may preserve more of that trend without forcing every
incumbent trade to endure a wider stop. Count repeated stop-outs and their
cumulative losses, not just profitable second attempts.

**C3: reclaim stale P2 pending capacity.** Current P2 limits can live 4,800
minutes. Keep price and entry selection unchanged, but cancel an unfilled
limit at the first completed H4 boundary where its original P2 coarse H4
eligibility or H4 RSI gate is invalid. Intrabar fills take precedence over
later close-time cancellation. Do not cancel just because a transient M5
trigger disappears, and do not force a market fill. Compare missed eventual
limit winners with profitable signals admitted after cancellation.

**Kill rule:** added entries must improve full-policy net economics after
costs; a positive standalone added-trade mean is insufficient if they displace
better baseline opportunities. Report P1/P2 separately, but do not select
different settings per side from these results.

## Work package D — extend the tail with a bounded slower exit

Owner: exit agent. First perform a diagnostic, not a parameter search.

For every original exit, retain the following 12 completed H4 bars of market
data, irrespective of subsequent trades. Measure executable continuation,
adverse excursion, fresh-entry opportunities, and existing stop/target reason.
Future excursions are descriptive labels, never tradable returns. Preserve
all exits in the analysis; do not select only the best historical winners.

Also audit first-passage paths to +1R/+2R/+3R and their subsequent outcomes.
Landmark analysis at 8/24 hours must condition on being alive at the landmark
and examine returns *after* it. An association between early MFE and final
profit partly reflects profit already earned; it is not incremental prediction.
Check the existing feature script's open-labelled H1/H4 indexing and fixed
bar-count horizons before describing those features as causal elapsed-hour data.

If exits repeatedly interrupt economically recoverable trends and C2 cannot
recover them, test one predeclared **80% original exit / 20% slower runner**:

- Split the original position at entry; total units and initial risk unchanged.
  Do not add 20% on top. Keep legacy exit decisions on a reference-size virtual
  position so reducing the core does not silently change its currency thresholds.
- The runner shares the original protective stop and follows family protection
  until the first completed H4 close with at least +1 original-entry R profit.
- At that close, use no take-profit for the runner and a monotone stop at the
  more protective of the then-current stop and best completed H4 close since
  entry minus 3 completed-H4 ATR for longs, plus 3 ATR for shorts.
- Subsequently update only at completed H4 closes; the existing stop remains
  live intrabar. No retroactive application to the bar that created the update.
- Initially admit no new position while either sleeve remains open. Report
  capacity lost to the runner; a tail extension that blocks more valuable
  entries can lose at portfolio level.

The 20%, 1R, and 3ATR settings are coarse research choices, frozen before
replay, not proven optimal values. This differs from the rejected tighter
trailing overlays: only a small sleeve changes exit policy and may outlast the
family exit. It also has a real cost—giveback, financing, and occupied capacity.
If the diagnostic has few affected campaigns or the candidate fails, park it;
do not tune the fraction, activation point, and ATR multiple until it wins.

## Work package E — independent automated challengers

Owner: challenger agent. This is a first-class research track, not contingent
on the roll idea succeeding. Allocate at least as much research effort here
as to B. Its question is whether P1/P2's complex entry conjunction is the best
way to participate in EUR/USD trends at all.

**E1: price breakout with continuation entries.** Build a symmetric long/short
entry rule using completed bars only:

- Direction: latest completed H4 close above H4 EMA(100), with EMA(100) above
  its value three completed H4 bars earlier, for longs; reverse for shorts.
- At each H4 open, freeze the highest high and lowest low of the preceding
  20 completed H4 bars. Enter on the first completed M15 close crossing the
  corresponding boundary while the direction condition holds.
- Transact at the next available executable quote. Allow one entry attempt per
  direction per H4 bar, one total position, and no pyramiding.
- A repeated signal requires a completed M15 close back inside the current
  boundary followed by another crossing. Do not buy every bar above a level.

Hypothesis: direct price confirmation captures opportunities excluded by
multi-indicator synchronization. Risks: false breakouts, worse entry prices,
and concentration in already-captured trends. It may fail the frequency goal;
measure this rather than assuming a breakout rule trades more often.

**E2: pullback-resumption entries.** Use the same H4 directional condition:

- Long setup: a completed M15 bar touches or crosses below its M15 EMA(20).
  Arm a setup for the next four completed M15 bars. While armed, the first
  close above the immediately preceding M15 bar's high triggers a long.
  Reverse the comparisons for shorts.
- Execute next quote. Cancel the setup on H4 direction invalidation or after
  four bars. Do not extend expiry on every additional touch; after expiry,
  require a fresh crossing from the trend side of EMA(20) before rearming.
- One attempt per direction per H4 bar, one total position. Clear the setup
  on entry; ignore setups formed while occupied for the initial experiment.

Hypothesis: retracements provide repeated trend participation at less extended
prices. Risks: entering the beginning of a reversal and serial whipsaws. This
is structurally different from predicting eventual top winners from RSI.

For both engines, initially use 1.5 completed-H4 ATR as the protective entry
distance and fixed 1,000 units. Reject missing/invalid ATR or broker-invalid
orders. No profit target is imposed by the entry engine itself.

**Exit challenger X: homogeneous ATR management.** Keep the initial stop live;
at each completed H4 close, ratchet a stop to best completed H4 close since
entry minus 3 current H4 ATR for longs, plus 3 ATR for shorts. Never loosen
it. No take-profit, oscillator gate, break-even jump, or discretionary exit.
Price levels—not currency profit—govern the exit, so changing units cannot
silently change decisions. Execute existing stops intrabar; new stop decisions
take effect only after the observation that produced them.

Run a deliberately small 3×2 matrix: original entries, E1, E2 crossed with
original exit families and X. Original entries with original exits reproduce
the benchmark. For E1/E2 with original families, seed the family's original
profile-specific target distance and route long/short to the corresponding
family; record that initialization explicitly. For original entries with X,
retain original entry stops/order types but remove their targets, so the exit
comparison changes only exit management. Other cells use the ATR entry stops
defined above. Do not interpret cross-row differences as timing alone: entry
risk geometry also changes. A later matched-stop ablation can resolve that
confound if a challenger survives.

All six cells include the same capacity and cost model. No grid over lookback,
EMA period, pullback expiry, ATR multiplier, or side-specific settings. The
20/100/3/4 choices are coarse specifications, not estimated optima. If a cell
survives, perturb one parameter at a time by roughly ±25% to check stability;
record every trial and do not select the best perturbation as a new winner.

Compare (a) standalone economics, (b) incremental opportunities versus P1/P2,
and (c) net P&L during P1/P2's losing months. A merely different indicator
does not establish diversification. If a challenger offers complementary
after-cost returns, test a fixed 50/50 allocation of a common risk budget to
incumbent and challenger, not two full-size systems stacked together. Shared
EUR/USD directional exposure and simultaneous worst-case stop risk must be
reported and capped; profitable stops do not create unlimited new risk budget.

**Follow-on methods, gated by evidence:**

- Multi-instrument portfolio: test a surviving dimensionless challenger on a
  frozen panel of liquid FX pairs with adequate bid/ask history and a shared
  currency-exposure budget. Earlier failure of scaled P1/P2 or D1 Profile 8
  does not refute this new H4/M15 design. It does mean portability must be
  demonstrated, and previously viewed pairs are reused validation data.
- Learned allocation: only after a larger event tape exists, compare fixed
  allocation with a strongly regularized, walk-forward estimate of each
  engine's *net expectancy*, using at most trailing volatility rank and trend
  efficiency initially. Predict the full outcome distribution/cost-adjusted
  mean, not just the probability of a top winner. Pool/shrink estimates toward
  the unconditional mean; no trade when incremental expected value fails a
  frozen cost margin. Minimum data adequacy and fitting choices must be
  registered before results are viewed. Sparse data means retaining fixed
  allocation, not escalating to a more flexible model.
- Do not begin with reinforcement learning, a large feature search, or an
  adaptive ensemble of dozens of variants. The present sample cannot support
  a convincing advantage from that flexibility. These remain possible later,
  but currently have a poorer evidence-to-complexity trade-off.

**Deliver:** the six-cell matrix, complete executable ledgers and equity,
incremental opportunity attribution, cost break-even, tail capture, and any
portfolio complementarity. A challenger may replace the incumbent if it wins;
preserving legacy rules is not an acceptance criterion.

## Measurement and decision rules for all agents

Use three distinct units:

1. **Ticket:** an actual fill/close accounting record.
2. **Exposure chain:** contiguous same-direction exposure with rolls stitched
   together; retain both original risk and cumulative cash P&L.
3. **Opportunity episode:** a shared, policy-independent interval for matching
   variants. Freeze episodes from the first completed-H4 coarse eligibility
   onset until that side's coarse eligibility first fails at a completed H4
   close. Flag episodes where both sides qualify; do not count them as
   independent observations. Keep post-episode P&L attribution transparent.

Primary comparison: incremental net USD and daily equity at the same units,
with mark-to-market drawdown, worst month, time underwater, turnover, carry,
and exposure. Add constant-risk portfolio replay only after unit consistency
is verified. Report arithmetic R summaries as diagnostics, not equity.

Tail report: baseline's top 5% of opportunity episodes, candidate P&L during
those same episodes, retained aggregate profit, new profitable episodes,
and capture of comparable market excursions. Also report worst tail losses
and concentration after removing top 1/3/5 episodes. Removing exactly 20
tickets from differently segmented ledgers is not the decision criterion.

Proposed historical screening gates, frozen before new runs:

- Frequency candidate: at least 20% more genuine entry episodes or flat-to-
  exposed admissions, reported alongside re-entry chains; not just roll tickets.
- Positive incremental net USD over the full executable replay after costs,
  with incremental results separately shown for 2015–2018 and 2019–2026.
- No more than 10% worse mark-to-market maximum drawdown at fixed units, and
  at least 95% aggregate profit retention on baseline top-tail episodes.
- Improvement not wholly explained by the single best incremental episode.
- Re-evaluate at 0.1/0.3/0.5 pip slippage per side and next-bar execution;
  report break-even costs and explicitly label financing assumptions.

These thresholds express the desired trade-off, not statistical proof.
If historical gates pass but intervals are wide, label the result promising,
not validated. An exit candidate can advance without the frequency threshold.

Use paired calendar-block resampling of candidate-minus-baseline daily P&L,
with 20/60 trading-day blocks as predeclared dependence sensitivities. Report
intervals and effect sizes, not just p-values. Cluster event diagnostics by
episode; 179 related rolls do not create 179 independent trials. Bootstrap
drawdown is supplementary and does not make path risk precisely known.

All currently inspected 2015–2026 results are development/reused validation
data. Re-splitting them cannot manufacture an untouched test. Use expanding
chronological folds to diagnose stability, purging boundary-crossing outcome
labels from fitting. Document that this does not erase earlier research reuse.
Reserve truly unexamined data, or forward observations after specification
freeze, for confirmation. Maintain the full trial inventory; optional deflated
Sharpe analysis must use daily returns and disclose uncertainty about the
number of prior trials. The [Deflated Sharpe Ratio paper](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf)
explains why selection across many backtests inflates apparent performance.

## Agent handoff and next decision

Agents A–E should implement research-only modules in separate owned files.
Do not edit production strategies or overwrite old artifacts. Use a common
read-only benchmark/tape from A and isolated output directories. Do not
silently broaden candidate grids. Report nulls, unfilled orders, failures,
and insufficient sample size as results.

Each return packet must contain:

- Exact hypothesis and frozen parameters; commands and code/data hashes.
- Every attempted arm, including failed arms and implementation corrections.
- Orders, signals, trades, exposure-chain/episode attribution, daily/M5 equity.
- Year/profile breakdown, paired differences with uncertainty, cost stress,
  tail retention, displaced baseline opportunities, and execution exceptions.
- Five largest gains and five largest losses versus baseline, with timelines
  explaining the mechanism and whether it was available in real time.
- A concise recommendation: reject, retain for further research, or freeze
  for forward shadow observation. No production promotion from this study.

Recommended order: **A → B, C, and E → D if justified → one combined test**.
Combine at most one surviving entry change with one surviving lifecycle/exit
change in a 2×2 ablation: baseline, entry-only, exit-only, both. Interaction
matters because longer holds and earlier entries change future opportunity
admission. Freeze the selected specification before a new forward test.

Return A first, then B and E if agent time is limited. B determines whether
the current leading idea is genuine management value, reporting inflation,
or costly churn. E tests whether a more fundamental replacement deserves
priority; C is the cheaper route to increasing incumbent entry frequency.
