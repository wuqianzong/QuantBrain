# QuantBrain strategy catalog

This catalog is the authoritative map of strategy families, broker variants,
research experiments, and retained historical code. A source file existing in
the repository does **not** mean that the strategy is enabled.

For the operational wiring between the console, OANDA adapter, P1/P2 entries,
automatic exits and P5 variants, see the
[Python-enabled OANDA strategy pipeline](architecture/python-oanda-strategy-pipeline.md).

## Status vocabulary

| Status | Meaning |
|---|---|
| Selected in MetaTrader | Called by the copied EA source, subject to its inputs and guards |
| Runtime-capable | Has an execution path, but still requires valid configuration and safety gates |
| Research only | May generate data or models; must not submit orders |
| Reference only | Preserved for history or possible reuse; not selected by current wiring |
| Superseded experiment | Reproducible comparison, not a deployment candidate |

## Profile 5 variants

| Catalog ID | Broker | Primary/context | Exit-label contract | Model/data lineage | Status |
|---|---|---|---|---|---|
| `mt5-profile5-ai-h1` | MetaTrader | H1/H4 | Historical MQL5 behavior; source still contains temporary switches described by the parity audit | MetaTrader data and MetaTrader model | Selected in copied MetaTrader source when `testID` is 0 or 4 |
| `oanda-profile5-h1-v1` | OANDA | H1/H4 | SL 1.5 H1 ATR, TP 2 H1 ATR, 48 H1 bars, bid/ask-aware | OANDA H1/H4 data; `mt5-standard-v1` indicators | Failed aligned purged walk-forward: PF 0.783, AUC 0.497; orders disabled |
| `oanda-profile5-v2.0` | OANDA | H1/H4 | Same H1 trading label with redesigned OANDA-native features | OANDA only | Research only; walk-forward AUC 0.495 |
| `oanda-profile5-v2.0-cross-v1` | OANDA | H1/H4 plus currency context | Same H1 trading label | OANDA EUR/USD and OANDA cross-pair data | Research only; walk-forward AUC 0.495 |
| `oanda-profile5-h3-v1` | OANDA | H3; H12 reserved for future context research | SL 1.5 H3 ATR; fixed 2-ATR baseline or uncapped RSI runner; M15 resolution | OANDA only; `mt5-standard-v1` indicators | Research only: fixed baseline PF 0.974; aligned one-position moderate-cost recent runner PF 1.104 |
| `oanda-profile5-metatrader-legacy-label` | OANDA | H1/H4 | Reproduces the old one-price-stream MetaTrader label for diagnosis | OANDA inputs, comparison-only label | Superseded experiment |
| `oanda-profile5-h4-risk` | OANDA | H1/H4 | Experimental H4 ATR barriers | OANDA only | Superseded experiment |

## Profile 7 variants

| Catalog ID | Broker | Primary/context | Economic mechanism | Status |
|---|---|---|---|---|
| `oanda-profile7-h4-trend-pullback-v1` | OANDA | H4 | Ordered multi-speed trend; enter pullback recovery; ATR trailing exit | **Rejected in development; research only** |
| `oanda-profile7-tsmom-development` | OANDA | H4/monthly | Absolute multi-horizon time-series momentum | **Rejected in development; research only** |
| `oanda-profile7-xsmom-development` | OANDA | Monthly | Long strongest and short weakest non-USD currencies | **Rejected in development; research only** |
| `oanda-profile7-fix-reversal-development` | OANDA | M15/fixing windows | Institutional fix inventory reversal | **Gross pattern exists, but rejected after OANDA costs** |

Profile 7 is a clean Python/OANDA namespace and does not modify MetaTrader
Profile 5 or Profile 6. It has no order path. Its reserved cross-pair validation
markets were not downloaded because no development candidate passed. The full
decision trail is in `docs/architecture/profile7-research-record.md`.

The H3 variant deliberately shares the fresh Bollinger 20/2 breakout rule and
the 1.5/2 ATR payoff rule with Profile 5. It does not reuse H1 candles, H1
feature values, or an H1-trained model. Its unique strategy ID is
`oanda_profile5_h3_001`, schema is `oanda-profile5-h3-v1`, and client order IDs
start with `qb-p5h3-` to prevent collision with H1.

The first H3 ground-truth dataset contains 2,021 ungated candidates from
2015-01-21 through 2026-08-26. Its target-before-stop rate is 42.65% and its
implied profit factor is 0.992. This is close to, but still below, the 42.86%
theoretical break-even rate. Financing, slippage, latency, and rejected orders
remain outside this label study.

## Retained MetaTrader strategies

| Family | Main source | Current copied-EA wiring | Purpose |
|---|---|---|---|
| Profile 1 — uptrend continuation | `profile_1_uptrend.mqh` | Initializer call commented out | Rule-based long trend continuation; reference only |
| Profile 2 — downtrend continuation | `profile_2_downtrend.mqh` | Initializer call commented out | Rule-based short trend continuation; reference only |
| Profile 3 — volatility snap-back | `profile_3_snapback.mqh` | Initializer call commented out | Mean reversion; reference only |
| Profile 4 — recycler | `profile_4_recycler.mqh` | Initializer call commented out | Recycles Profile 3 setups using pending orders; reference only |
| Profile 5 — rule-based inverter | `profile_5_inverter.mqh` | Included indirectly but not selected | Earlier filtered/non-AI trend version; reference only |
| Profile 5 — AI inverter | `profile_5_inverter_ai.mqh` | Selected when `testID` is 0 or 4 | Current copied-EA Profile 5 path |
| Profile 6 — AI breakout | `profile_6_breakout_ai.mqh` | Initializer call commented out | Separate breakout family; reference/research only |
| Older monolithic strategies | `OldStrategy.mqh` and legacy functions in `strategies.mq5` | Direct entry calls commented out | Historical reference only |

The EA still calls the MACD-uptrend, MACD-downtrend, and mean-reversion exit
managers. The Profile 5 trailing-manager call is commented out. These exit
calls should be audited before re-enabling any older entry family because an
entry being disabled does not automatically make every shared exit path inert.

## Shared rule-based trend families

Profiles 1 and 2 and their two dynamic exit families now also have a
broker-neutral Python implementation. The original MQL5 remains preserved and
is still the MetaTrader behavioral reference.

| Python contract | Entry identity | Shared exit family | Status |
|---|---:|---:|---|
| `RuleBasedTrendEntries.profile1()` | `73834` | first five digits `73834` | Console-managed OANDA practice runtime and causal historical replay implemented; forward validation in progress |
| `RuleBasedTrendEntries.profile2()` | `63834` | first five digits `63834` | Console-managed OANDA practice runtime, GTD limit orders, and causal replay implemented; forward validation in progress |
| `UptrendExitFamily` | any strategy | prefix `73834` | Broker-neutral protection engine wired to OANDA trade management |
| `DowntrendExitFamily` | any strategy | prefix `63834` | Broker-neutral protection engine wired to OANDA with persistent profit tracking |
| `RuleBasedAddonConfig` (Slot 2 Strict-Child) | `73834` / `63834` (`-s2-`, `s=2\|parent=<id>`) | prefix `73834` / `63834` (`0.5×` scale) | Implemented in console/runtime (off by default in production config; active on Demo `EUR_USD` & `USD_JPY` P1/P2). See [P1/P2 Strict-Child Slot 2 spec](architecture/p1p2-cond-adx-addon-strategy.md) |

The prefix sharing is intentional. For example, `73834`, `7383401`, and
`738348` belong to the same broker-neutral uptrend exit family while retaining
independent entry identities. The OANDA service applies this first-five-digit
rule to both exact and longer derived magic identities. The OANDA
rule-based service translates decisions into OANDA orders and trade-management
operations; another broker can reuse the rules through its own lifecycle
adapter. This is functional migration, not proof that OANDA results match
MetaTrader. Historical economic replay is complete; tick parity and sustained
practice validation remain outstanding.

The first OANDA replay covers 2020-01-01 through 2025-10-31 using 509,420
captured M5 bid/ask bars, 1,000 units, spread-aware execution, 0.1 pip slippage
per side, conservative stop-first intrabar ordering, and one-position OANDA
netting safety. Combined Profile 1/2 results are 237 trades, 36.71% winners,
profit factor 1.598, and +$318.35 before financing. Profile 1 PF is 1.703 and
Profile 2 PF is 1.468. Five of six calendar years are profitable; 2021 is
slightly negative. The stored MetaTrader report over the comparable period has
362 trades, 34.81% winners, PF 1.665, and +$506.99. Similar economics support
the migration, but the different event count means this is not tick parity.

An entry-only control kept the original fixed stop and take-profit but disabled
both shared dynamic exit families. It made +$293.37 from 105 trades with PF
1.740, 20.00% winners, a $103.71 maximum drawdown, and a 299.5-hour average
holding time. With the migrated exits enabled, net profit rose to +$318.35,
maximum drawdown fell to $45.63, and average holding time fell to 62.7 hours.
The lower PF with dynamic exits reflects many more completed trades, not a loss
of total profit. This control verifies that the exits materially improve risk
and capital turnover in this replay; it does not prove future performance.

The legacy indicator contract is `MACD(10,21,7,close)`. MetaTrader calculates
the fast and slow lines with EMA and the signal line with SMA. Python now
reproduces this explicitly, including MetaTrader's first-price EMA seed. Python
also reproduces standard MT5 rolling `iATR(14)` and EMA-based `iADX(14)` rather
than their Wilder-smoothed alternatives. Earlier Python snapshots used an EMA
MACD signal, SMA-seeded EMA, Wilder ATR, or Wilder ADX; any data, result, or
model built with those implementations has a different feature lineage and
must not be treated as MetaTrader-indicator compatible without regeneration.

## Research utilities are not strategies

- `timeframe_sweep.py` compares the ungated rule across candle sizes.
- `sl_tp_sweep.py` compares payoff barriers for the H1 dataset.
- `metatrader_dataset_parity.py` diagnoses trainer parity.
- `h3_pipeline.py` builds H3 ground truth; it intentionally does not train or
  promote a model yet.
- `h3_speed_exit.py` falsifies the 30-M15-bar statistical speed exit; it is not
  part of the H3 strategy contract or runtime.
- `h3_rsi_path_analysis.py` describes rolling M15 RSI after entry. It finds
  stable winner/loss separation but does not implement an exit rule.
- `h3_rsi_exit.py` tests statistical average-RSI exits. Rolling rejection is
  rejected; a one-time 30-M15-bar RSI-60 test remains a research-only risk
  overlay candidate.
- `h3_rsi_t_sweep.py` compares Student-t thresholds 56–64 using development-only
  selection. The selected return improvement fails in the recent period.
- `h3_rsi_timing_sweep.py` tests elapsed-time, adverse-price, and profit-
  giveback timing. The proposed -1 ATR trigger fails; development selection
  retains the initial 30-M15-bar checkpoint.
- `h3_rsi_profit_crossing.py` tests the corrected decision at profitable +0.5,
  +1.0, and +1.5 ATR close crossings. Development selects +0.5 ATR for further
  validation; no crossing rule is active at runtime.
- `h3_rsi_profit_ladder.py` retests RSI at each +0.5 ATR profit rung. The
  Bonferroni-controlled ladder is the preferred research candidate, but remains
  inactive because yearly stability and recent expectancy are insufficient.
- `h3_rsi_uncapped_runner.py` removes the +2 ATR cap and tests every +0.5 ATR
  rung. Nominal repeated RSI exits expose a profitable right tail, but lose a
  literal multiple-test interpretation and remain research-only.
- `h3_rsi_dynamic_gate.py` learns rung-specific RSI references on 2015–2020
  with no 48-H3-bar holding deadline. They fail to beat constant RSI 60 on
  development, recent, or full-period expectancy, so they are not selected.
- `h3_rsi_unlimited_horizon.py` removes the 48-H3-bar deadline from the
  uncapped constant-RSI runner. Both chronological periods improve, but
  financing and long-tail portfolio exposure remain unmodeled.
- `h3_context_gate_panel.py`, `h3_context_gate_experiment.py`,
  `h3_confirmation_entry.py`, `h3_exit_policy_panel.py`,
  `h3_exit_policy_experiment.py` and `h3_entry_refinement_experiment.py`
  measure the entry-information bound, audit the RSI exit statistic and test a
  learned rung-exit policy across all seven majors and the 2005-2014 holdout.
  All fail the production bar; see the profitability analysis document.
- Files under `research/P5/` and `research/P6/` are historical or exploratory
  trainers and audits unless a catalog entry explicitly promotes them.

## Change-control rules

1. Every broker/timeframe variant receives a unique catalog ID, strategy ID,
   schema name, dataset, model artifact, report, log identity, and order-ID
   namespace.
2. Rules may be shared, but broker observations, feature values, labels, models,
   and execution results may not cross broker or timeframe boundaries.
3. Changing timeframe changes the strategy contract. It requires rebuilding
   labels and features and retraining the model; it is never a runtime-only
   configuration edit.
4. Research completion does not enable trading. Promotion requires walk-forward
   validation, practice forward testing, an explicit model path, and a separate
   order-submission decision.
5. A strategy removed from active wiring is retained as reference unless the
   owner explicitly asks to delete it.

## H3 work sequence

1. **Complete:** isolate the H3 rule contract and build bid/ask-aware ground
   truth at M15 exit resolution.
2. **Complete:** audit band-breakout depth. A 0.50-ATR development optimum
   failed the 2021–2026 test, while 2 ATR produced only 10 total signals. Keep
   breakout depth as a continuous feature rather than a hard gate.
3. **Complete:** test M15, M30, and H1 entry timing. M30 confirmation won in
   development but failed validation. M15 band retest/resumption was marginally
   positive in aggregate validation but negative in every year from 2023–2026,
   so it remains a feature hypothesis rather than the trigger.
4. **Complete:** run the direction checkpoint. H3 adds more than a longer
   holding period and its derived candles match native OANDA H3, but its recent
   triggers underperform year/side-matched random entries. Pause fine tuning.
5. Next: attempt bounded falsification through cross-pair replication,
   predeclared regime tests, and cost/concurrency-aware portfolio simulation.
6. **Diagnostic complete:** loss cases contain no strong stable entry-time
   separator. High volatility and the 09:00 UTC signal bucket are post-hoc
   hypotheses; 27.5% of losses first advance at least 1 ATR, making exit-path
   behavior a separate research question.
7. **Exit diagnostic complete:** the 30-M15-bar mean-speed test reduced some
   eventual losses but also truncated too many eventual winners. Every tested
   rule reduced recent-period PF versus no speed exit; do not promote it.
8. **Path diagnostic complete:** 30-bar average direction-aligned M15 RSI
   separates eventual winners and losses at causal checkpoints in both periods
   and both directions. Test actual exit economics before drawing a trading
   conclusion.
9. **Exit diagnostic complete:** continuously testing average RSI damages
   expectancy. A single RSI-60 test after 7.5 hours materially reduces
   drawdown and modestly improves net P&L, but has mixed development/recent PF
   and no untouched holdout; keep it research-only.
10. **Threshold diagnostic complete:** Student-t threshold tuning selects RSI
    56 at 1% on development, but it underperforms the no-exit baseline in the
    recent period. RSI near 60 still reduces drawdown without a stable PF gain.
11. **Timing diagnostic complete:** checking at an adverse -1 ATR close cannot
    pay for eventual recoveries before the -1.5 ATR stop. Later fixed-time and
    profit-giveback checks are unstable across periods; retain 7.5 hours only
    as a research drawdown overlay.
12. **Profit-crossing diagnostic complete:** a statistical RSI decision at
    +0.5 ATR improves PF in both chronological periods and reduces drawdown,
    although development net P&L slips slightly. The attractive +1.5 ATR result
    is secondary because development did not select it and only 28 losses drive
    its full-history rescue benefit.
13. **Incremental ladder diagnostic complete:** Bonferroni-adjusted checks at
    +0.5, +1.0, and +1.5 ATR improve aggregate PF and drawdown in both periods,
    but only 6 of 12 years improve and recent expectancy remains negative.
14. **Uncapped-runner diagnostic complete:** removing +2 ATR while checking
    every +0.5 ATR at nominal 5% produces full PF 1.042 and recent PF 1.006,
    with outcomes extending beyond +12 ATR. A no-exit runner and formal alpha-
    spending both fail, while yearly stability and omitted costs block release.
15. **Dynamic-gate diagnostic complete:** development continuation means imply
    rung gates from 58.81 to 60.28, but rung AUCs remain near random. Dynamic
    gates overfit development and reduce recent PF from 1.006 to 0.990 versus
    constant RSI 60; keep the constant gate.
16. **Holding-horizon diagnostic complete:** removing the 144-hour deadline
    raises full PF from 1.042 to 1.086 and recent PF from 1.006 to 1.051. Only
    50 trades extend, with a 62.8-day maximum.
17. **Portfolio and cost diagnostic complete:** one-position-at-a-time is
    materially stronger than overlapping independent trades and retains 1,023
    trades. Using current side-specific OANDA financing as a forward stress,
    plus 0.10 pip slippage per side, produces full PF 1.120 and recent PF 1.163.
18. **Risk diagnostic complete:** current-rate costs at 0.25% stop risk produce
    about 1.48% annualized return and 10.2% M15 mark-to-market drawdown. A
    development-selected cooldown fails recent validation, so keep zero
    cooldown. The return/drawdown ratio and annual instability still block
    release.
19. **Frozen cross-market replication passes provisionally:** without retuning,
    USD/JPY produces 882 resolved one-position trades, forward-cost-stressed PF
    1.134 overall and 1.233 recently. Its weak regimes differ from EUR/USD.
20. **Two-instrument portfolio passes the historical annual-mean gate:** 1,905
    trades produce PF 1.127 overall and 1.196 recently under current-rate cost
    stresses. The year-block bootstrap 95% mean-annual interval is +2.7 to
    +32.4 ATR. Synchronized M15 simulation at 0.25% risk per instrument gives
    2.98% annualized return and 8.01% drawdown. The orderless forward collector
    is implemented and initialized; the required continuous sample is still
    missing.
21. **Financing-regime stress added:** because uncapped positions can remain
    open for weeks, the frozen two-instrument portfolio is now replayed under
    symmetric adverse annual financing rates. The historical PF 1.05 capacity
    is a 2.741% annual charge on every side and net break-even is 4.147%; daily
    OANDA rate capture and a current-cost release gate remain mandatory. This
    is sensitivity evidence, not a reconstruction of historical swaps.
22. **Predeclared major-FX replication panel fails:** the frozen rule was tested
    without retuning on GBP/USD, AUD/USD, NZD/USD, USD/CAD, and USD/CHF. Zero
    of five instruments pass; after embedded spread and 0.10 pip slippage per
    side, the 5,114-trade panel has PF 0.908 overall and 0.885 in 2021-2026.
    The annual block-bootstrap mean interval is entirely negative. This blocks
    broad deployment and means the selected EUR/USD and USD/JPY result cannot
    be treated as production proof. Their orderless forward test continues.
23. **Pooled entry-gate route rejected:** an instrument-blind, equal-market-
    weighted logistic gate used all 14 existing H3 diagnostics plus direction,
    purged unresolved outcomes at time boundaries, selected on 2019-2020, and
    tested on 2021-2026. A marginal validation PF of 1.051 collapsed to PF
    0.846 and -211.1 ATR across 1,577 test trades. Do not tune another entry
    gate on these now-inspected markets; require new forward data.
24. Only if the remaining falsification tests pass, design H3-native features without inheriting the noisy
   H1/H4 feature set blindly.
25. Train with purged chronological walk-forward validation using a label purge
   derived from the now-unbounded realized holding duration, not the obsolete
   144-hour window.
26. Run the production-equivalent H3 exit policy in shadow mode and compare
   every checkpoint decision against the research implementation.
27. If the release gate passes, add a dry-run H3 inference service and compare
   its live candidate stream with the historical builder.
28. Only after practice forward testing may runtime promotion be considered.
29. Treat 75 shadow trades as an operational gate only. Rolling historical
    calibration shows it has little standalone power to distinguish the small
    edge from a centered null. Require at least 12 continuous months and 150
    untouched shadow-plus-practice trades before any live review.
30. **Forward power gate corrected:** the selected costed return has mean 0.110
    ATR and standard deviation 2.601 ATR. Estimated one-sided power is only
    10.0% at 75 trades and 13.0% at 150; approximately 3,482 independent trades
    are needed for 80% power under optimistic assumptions.
31. **Untouched pre-2015 holdout fails and rejects production development:**
    the frozen 2005-2014 EUR/USD plus USD/JPY test contains 1,851 trades but
    produces PF 0.936, -105.2 ATR, and only 3 of 10 positive years under the
    preregistered adverse cost model. EUR/USD PF is 0.964 and USD/JPY PF is
    0.909. The existing collector remains orderless research observation only;
    it cannot qualify this strategy for practice or live orders.

32. **Entry-information bound measured (2026-09-07):** a pooled, purged
    walk-forward across all seven majors with 47 signal, regime and
    cross-market features reaches out-of-sample AUC 0.52-0.54 against a
    label-permutation null of 0.49-0.52; no selected subset exceeds PF 0.93
    and the reverse-time 2005-2014 test gets worse under selection. On this
    outcome distribution a gate needs AUC about 0.65 for PF 1.3. Thirteen
    further intra-bar M15, entry-time RSI and seasonality features and two
    alternative targets do not move the bound. Deferred confirmation entry at
    +0.5/+1.0 ATR also fails (modern PF 0.881/0.869).
33. **Exit statistic audited:** the 5% HAC Student-t test is effectively the
    threshold "30-bar mean directional RSI below about 57.5" (24-26%
    rejection at every rung). The best threshold is 60 in 2015-2020, 54 in
    2021-2026 and 50 in 2005-2014, so no recalibration is stable.
34. **Learned rung-exit policy fails:** on stop-only path records with 29
    causal features, next-rung AUC is 0.63-0.81, but the validation-selected
    policy scores PF 0.773 forward and 0.838 reverse-time versus 0.883 and
    0.955 for the frozen RSI rule.
35. **Programme closed:** the H3 breakout family cannot reach the +0.25 ATR
    per-trade production bar by entry gating, exit recalibration or learned
    exits. See `docs/architecture/profile5-h3-profitability-analysis.md`
    for the evidence and the successor protocol.

## P1/P2 exit-overlay study (2026-09-08)

`docs/architecture/p1p2-exit-overlay-study.md` tests seven predeclared exit
overlays on top of the unchanged Profile 1/2 rules and shared exit families,
on EUR/USD 2020-2025 and three untouched panels (EUR/USD 2015-2019, GBP/USD
and AUD/USD 2020-2025). No overlay improves the families in-sample or
consistently out of sample. The baseline itself falls from PF 1.60 in-sample
to PF 1.05 across the 626 out-of-sample trades; EUR/USD alone holds PF 1.44
over 389 trades 2015-2025. Scripts: `research/oanda_rule_based/exit_overlay_*.py`.

## Profile 8 proposal

`docs/architecture/profile8-diversified-trend-proposal.md` proposes the
successor: slow, volatility-scaled trend following on OANDA's 49 non-FX CFDs
with weekly rebalancing and portfolio-level risk. Feasibility evidence (D1,
2004-2026, all 127 account instruments) is under `research/oanda_universe/`
and `artifacts/oanda_universe_d1/`. FX trend is gross-negative on this data;
the non-FX portfolio has gross Sharpe 0.42 over 2005-2026 and its net value
is decided by financing. Status: proposal only; no strategy ID is active.

## Profile 7 work sequence

1. **Complete:** freeze a new strategy ID, causal mechanics, full cost model,
   staged gates, and untouched cross-pair panels before inspecting outcomes.
2. **Rejected:** H4 trend pullback baseline, PF 0.804 on 1,304 development
   trades across seven majors.
3. **Rejected:** absolute time-series momentum and its cadence-corrected
   weekly/monthly versions; best development PF 0.771 before correction and
   0.579 after correction.
4. **Rejected:** monthly cross-sectional currency momentum; best development
   PF 0.761.
5. **Rejected after costs:** institutional fixing reversals show gross midpoint
   PF 1.085 but net OANDA PF 0.724. A causal high-volatility gate reaches only
   PF 0.798.
6. **Protected:** no reserved cross-pair panel was downloaded. A materially new
   future hypothesis can preregister against those markets.
