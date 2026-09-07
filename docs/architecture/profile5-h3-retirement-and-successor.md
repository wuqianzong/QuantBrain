# Profile 5 H3 Retirement and Successor Decision

## Decision status

`oanda_profile5_h3_uncapped_shadow_v1` is rejected for production development.
It may remain running only as an orderless, audited research observation. It
must not place practice or live orders, and it must not be relabeled as a
successful strategy because later operational metrics look clean.

This is an evidence decision, not a software-quality decision. The broker
adapter, state recovery, logging, risk sizing, and shadow audit machinery may
be reused by a future strategy. The entry/exit hypothesis did not earn that
right.

## Evidence that controls the decision

1. The selected 2015-2026 EUR/USD plus USD/JPY portfolio was historically
   positive after modeled costs: 1,905 trades, PF 1.127.
2. A five-instrument major-FX panel was frozen before download and tested
   without retuning. Zero of five instruments passed; 5,114 combined trades
   produced PF 0.908 overall and PF 0.885 in 2021-2026.
3. A pooled instrument-blind feature gate selected PF 1.051 on 2019-2020, then
   failed on 2021-2026 with PF 0.846 and -211.1 ATR across 1,577 trades.
4. A 2005-2014 EUR/USD plus USD/JPY holdout was frozen before download. It
   failed with 1,851 trades, PF 0.936, -105.2 ATR, and 3 of 10 positive years.
5. The selected return has mean 0.110 ATR and standard deviation 2.601 ATR.
   Under optimistic independence assumptions, approximately 3,482 untouched
   trades are needed for 80% one-sided power at 5%. The documented 75- and
   150-trade checkpoints are operational checks, not profitability proof.

The cross-sectional and untouched temporal failures outweigh the favorable
selected-period result. Continuing to tune thresholds or models against these
now-inspected outcomes would increase selection bias rather than evidence.

## Enforcement

The shadow report reads the frozen pre-2015 holdout report. Unless that report
has status `PASSED` and every preregistered check is true, the report uses
classification `RESEARCH_REJECTED_SHADOW_OBSERVATION_ONLY` and
`eligible_for_practice_review` remains false regardless of elapsed time, trade
count, profit factor, or operational health.

No override environment variable is provided. A successor must use a new
strategy ID and evidence record; editing the failed report is not a valid
promotion path because its digest is exposed by the shadow report.

## Permissible next paths

### Recommended: start a new strategy version

A successor may reuse infrastructure but not inherit the rejected strategy's
claim of edge. Before downloading or inspecting its validation data, freeze:

- the economic hypothesis and expected source of return;
- instruments and broker-specific data lineage;
- candle construction, entry, exit, and position concurrency;
- spread, slippage, financing, and latency assumptions;
- development, validation, and untouched test periods or markets;
- the complete model and hyperparameter search space, if any;
- minimum trade counts and all pass/fail thresholds;
- multiple-testing controls and a rule that reports every attempted market;
- a terminal rejection rule that cannot be weakened after results are known.

The successor should target a materially larger effect than 0.110 ATR per
trade. Higher trade frequency alone does not solve a weak or unstable edge.

### Continue the rejected collector as research observation

The current orderless collector can preserve prospective evidence about data
parity, costs, and operational reliability. Its results cannot promote the
rejected strategy. If retained, no threshold may be tuned on its accumulating
sample.

### Stop the collector

Stopping it saves API calls and local runtime. Preserve the state file, chained
audit journal, reports, frozen specifications, and raw datasets so the failed
result remains reproducible.

## Minimum successor promotion contract

A future candidate is not production-ready merely because one backtest is
profitable. At minimum it must have:

1. positive cost-complete performance in development, chronological
   validation, and a genuinely untouched test;
2. a predeclared cross-market or cross-regime replication result that passes
   without dropping failures;
3. enough trades for the stated statistical power target, calculated from the
   untouched effect and variance rather than chosen in advance for convenience;
4. stable yearly and side-level behavior with a block-bootstrap lower bound
   above zero;
5. production/research signal and exit parity;
6. an uninterrupted orderless shadow period with complete costs and audit
   integrity;
7. supervised practice execution with broker reconciliation and broker-side
   protective stops;
8. a separate explicit user decision before enabling live orders.

Passing software tests proves implementation consistency, not profitability.

## Authoritative evidence

- `artifacts/oanda_profile5_h3/reports/replication_panel.json`
- `artifacts/oanda_profile5_h3/reports/cross_market_failure_analysis.json`
- `artifacts/oanda_profile5_h3/reports/pooled_entry_gate.json`
- `artifacts/oanda_profile5_h3/reports/pre2015_holdout.json`
- `artifacts/oanda_profile5_h3/reports/forward_gate_calibration.json`
- `artifacts/oanda_profile5_h3/reports/shadow_forward_report.json`
- `research/oanda_profile5/h3_replication_panel_spec.json`
- `research/oanda_profile5/h3_pre2015_holdout_spec.json`
