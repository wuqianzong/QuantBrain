# QuantBrain Refactor Status

## Objective

The refactor separates reusable quantitative rules from broker-specific data,
models, and execution. It preserves the existing MetaTrader route while adding
a direct OANDA route and operational evidence suitable for unattended practice
runs and later debugging.

## Completed in the current development work

- Introduced installable Python packaging and deterministic package imports.
- Added broker-neutral `Candle`, `Quote`, `OrderIntent`, and `ExecutionResult`
  contracts.
- Added a broker adapter interface and MetaTrader compatibility wrapper.
- Added an OANDA v20 REST adapter for candles, pricing, account summaries,
  incremental transactions, duplicate-order lookup, market and GTD limit
  orders, open-trade/pending-order discovery, dependent-order replacement, and
  trade closure.
- Ported the effective active Profile 5 candidate, direction, and magic
  metadata into Python for the OANDA path. OANDA risk now uses the closed H1
  signal-bar ATR for its stop and target distances.
- Added Python implementations of the indicators and legacy snapshot field
  contract consumed by the existing feature extractor.
- Corrected the shared legacy MACD contract to MetaTrader's EMA(10)-EMA(21)
  main line with a 7-period SMA signal and OsMA difference.
- Aligned Python's recursive indicator math with MetaTrader 5: EMA now uses the
  platform's first-price seed, ATR uses the standard `iATR` rolling True Range
  average, and ADX reproduces standard EMA-based `iADX` rather than
  `iADXWilder`. The direct OANDA runtime now defaults to 1,500 warm-up candles.
- Ported rule-based Profile 1 and Profile 2 entries plus the intentional
  `73834`/`63834` magic-prefix exit families into pure Python decision engines.
- Added an OANDA Profile 1/2 service that preserves the stateful M5/M15 MACD
  gate, dynamic M30/H4 scope, H4 entry cooldown, Profile 2 limit expiry,
  broker-persisted magic identity, home-currency conversion for legacy USD P/L
  thresholds, and persistent per-trade exit state. It is dry-run by default.
- Added a localhost-only, practice-environment-only strategy console. It shows
  the connected OANDA account alias and masked identity, controls P1/P2 entry
  enablement and sizing, controls the H3 shadow collector, reports worker
  health, and writes an audit record for every configuration change. Disabling
  a rule profile cancels its pending entries but preserves exits on open trades.
- Added a causal 2020-2025 OANDA P1/P2 replay using captured M5 bid/ask bars and
  the shared dynamic exits. It produced 237 trades, 36.71% wins, PF 1.598, and
  +$318.35 before financing, compared with PF 1.665 and +$506.99 in the stored
  MetaTrader report. This supports economic migration but does not establish
  tick-for-tick parity.
- Verified the exit migration with a fixed-stop/fixed-target control. Disabling
  dynamic exits produced +$293.37, $103.71 maximum drawdown, and 299.5-hour
  average holding time; enabling them produced +$318.35, $45.63 drawdown, and
  62.7-hour average holding time. The exits therefore improve risk and capital
  turnover in the historical replay.
- Kept MetaTrader and OANDA model identities separate. OANDA startup requires
  an explicit OANDA-trained model path and never falls back to an MT model.
- Made OANDA practice and no-order mode the defaults, with an additional live
  confirmation gate.
- Added idempotent client order IDs and broker-side duplicate lookup.
- Added rotating structured JSONL logs with cycle and signal correlation IDs.
- Added periodic account performance snapshots, drawdown tracking, and
  incremental transaction records that persist across restarts.
- Added a log-report command for performance and failure summaries.
- Added automated coverage for indicators, snapshots, Profile 5, both broker
  adapters, order safety, logging redaction, performance tracking, and reporting.
- Added a source-level Profile 5 parity contract, centralized the shared
  training/runtime constants, and aligned OANDA's default polling cadence with
  MetaTrader's 60-second timer.

## Deliberately preserved

- The MQL5 source remains available under `adapters/mql5/` and still executes
  the MetaTrader route in the terminal's confined Wine filesystem.
- Inactive and historical MQL5 strategies remain available for later review.
- Existing MetaTrader-trained models remain associated with MetaTrader data.
- Known legacy snapshot names and semantics remain stable where changing them
  could invalidate an existing feature/model contract.

## OANDA Profile 5 research result

- Added a paginated historical-data capture and labeling pipeline for OANDA H1
  bid, H1 ask, and H4 bid candles.
- Regenerated 6,723 OANDA-only Profile 5 observations from 2015 through 2026
  with the aligned `mt5-standard-v1` indicator contract, 1,500-bar causal
  history, hashes, and data-lineage manifests. The older 7,179-row lineage is
  preserved rather than overwritten.
- Trained and evaluated the first OANDA-only research model using anchored
  chronological walk-forward testing from 2021 through 2026.
- The aligned H1-risk candidate failed its release gate: aggregate
  purged out-of-sample profit factor was 0.783 at the fixed 0.50 threshold,
  ROC AUC was 0.497, and all six annual folds lost. It remains an ignored research
  artifact; `QB_OANDA_MODEL_PATH` was not changed.
- The aligned MetaTrader H1-ATR/single-price control also failed: correctly
  calculated purged out-of-sample profit factor was 0.849 and ROC AUC was
  0.499. Only the smaller 2026 fold was positive.
- The earlier H4-risk experiment is preserved under explicitly marked research
  filenames and is not the current OANDA risk contract.
- Compared M15 through H6 under both equal-time and equal-bar horizons. H1 was
  best for a strict 48-hour window; H3 was best under the original 48-bar rule.
- Added the isolated `oanda-profile5-h3-v1` research contract and generated
  2,021 OANDA H3 candidates using M15 bid/ask exit resolution. After MT5
  indicator alignment, its fixed 2-ATR/48-bar ungated profit factor is 0.974.
  The unlimited RSI-runner variant has recent embedded-spread PF 1.017; a
  one-position cap reaches moderate-cost recent PF 1.104, falling to 1.089
  under the stored current-rate financing stress. This remains research-only.
- Added a strategy catalog that distinguishes selected, runtime-capable,
  research-only, superseded, and reference-only variants.

## Not complete yet

- An OANDA model that passes release approval.
- Sustained practice-account shadow/soak testing and reconciliation against
  broker transactions; practice API integration itself is complete.
- Broker-aware sizing that replaces the initial configurable fixed OANDA units.
- Full portfolio constraints, exposure limits, and emergency account stops for
  the direct OANDA route.
- Tick-level MetaTrader-versus-Python event parity measurement for the newly
  operational Profile 1/2 path; the causal economic replay is complete.
- Automated MQL5 deployment, compilation, and integration testing on macOS Wine.
- Versioned request/response schemas and complete runtime build metadata in logs.

Until these items are completed, the direct OANDA route is a development and
practice framework, not a production-ready live trading release.

## Next recommended milestones

1. Design and audit H3-native OANDA features without blindly carrying forward
   the noisy H1/H4 feature groups.
2. Train the H3 model with a 144-hour purge and register it only if it passes
   chronological validation.
3. Add OANDA sizing and portfolio-risk policy tests.
4. Run dry, then practice-order, then sustained practice soak tests.
5. Review logs and produce a promotion report before considering live access.

Each milestone should be a reviewable commit. Model changes must record broker,
instrument, candle component, timeframes, feature schema, training period,
evaluation period, code revision, threshold, and artifact checksum.
