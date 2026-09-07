# Profile 5 MetaTrader/OANDA parity audit

## Decision

The canonical cross-broker strategy is the active MetaTrader Profile 5 fresh
Bollinger breakout rule, with one explicit correction requested by the owner:
OANDA stop and target distances use the closed H1 signal-candle ATR. Broker
data and trained models remain separate.

This means **rule parity**, not identical numeric signals. MetaTrader indicators
come from the MetaTrader feed and its model is trained from MetaTrader data.
OANDA indicators come from OANDA bid candles and its model is trained from
OANDA data. Different feeds, candle boundaries, spread and volume can produce
different candidates even when the rule is identical.

## Canonical shared contract

| Concern | Canonical value |
|---|---|
| Candidate timeframe | H1 |
| Context timeframes | H1 primary (`16385`), H4 secondary (`16388`) |
| Candidate candle | Previous closed H1 candle |
| Long trigger | H1 open below BB upper and close above BB upper |
| Short trigger | H1 open above BB lower and close below BB lower |
| Bollinger Bands | SMA 20, population standard deviation, 2.0 deviations, close price |
| Entry quote | Buy at ask; sell at bid |
| Stop | 1.5 times closed signal-candle H1 ATR(14) |
| Target | 2.0 times closed signal-candle H1 ATR(14) |
| Training horizon | 48 future H1 candles |
| Effective model threshold | 0.50 |
| Buy/sell legacy magic | `97383401` / `96383401` |
| Default size | MetaTrader 0.01 FX lot; OANDA 1,000 units |
| Evaluation cadence | 60 seconds |

For EUR/USD, 0.01 standard lot is normally 1,000 EUR, so the two default sizes
have the same nominal base-currency exposure. This is not yet a general sizing
conversion for every instrument.

The shared eight-feature schema, in model order, is:

1. `H1_IBB_Breach`
2. `H1_Vol_Change`
3. `H4_DI_Cap`
4. `H4_ADX_Main`
5. `MTF_Spatial_Deviation`
6. `H4_Trend_Persistence`
7. `H1_Spatiotemporal_Efficiency`
8. `H1_Momentum_Acceleration`

Both model files inspected by this audit declare these eight features in this
exact order. Both routes call the same Python `TrendFollowingEngine` feature
extractor, so feature logic is shared after a broker-specific snapshot exists.

## Same-dataset training parity proof

A controlled experiment ran the legacy MetaTrader trainer and the OANDA
trainer on the exact same 3,327 usable MetaTrader Profile 5 records. It repeated
the anchored walk-forward folds for 2021 through 2025, with identical feature
order, recency weights, validation split, XGBoost hyperparameters and 0.50
threshold.

Across every test row and fold:

- maximum probability difference was `0.0`;
- approve/reject verdict mismatches were `0`;
- trade counts, wins, losses and win rates were identical.

This proves training-implementation parity on a fixed dataset. The legacy
MetaTrader report nevertheless showed aggregate profit factor `1.5991` because
it valued each failed trade as -1.0 ATR. At the actual -1.5 ATR stop, the exact
same predictions produce profit factor `1.0661`. That is a reporting/accounting
difference, not a feature, training or prediction difference.

The reproducible experiment is
`research/oanda_profile5/metatrader_dataset_parity.py`; its generated report is
kept as a local ignored research artifact under
`artifacts/oanda_profile5/reports/metatrader_dataset_training_parity.json`.

## Verified matches

- OANDA uses bid candles, matching MetaTrader's chart-price convention.
- Both routes use the previous closed H1 candle and strict inequalities for the
  fresh upper/lower Bollinger crossing.
- Both routes use ask for buy entry and bid for sell entry.
- H1 and H4 snapshots use the legacy field contract expected by the existing
  extractor. In particular, `ema_50` and `ema_100` intentionally carry SMA,
  while `lwa_240` carries EMA.
- Indicator periods, methods, and recursive initialization match the MQL5
  handles: RSI 14, MACD 10/21/7, standard MT5 `iADX(14)`, Bollinger 20/2,
  standard MT5 rolling `iATR(14)`, SMA 5/25/50/100 and first-price-seeded EMA
  200/240. `iADX` must not be replaced by `iADXWilder`.
- OANDA training generates ungated Profile 5 candidates before fitting its own
  model. It does not use the MetaTrader model or MetaTrader observations.
- OANDA training and runtime now import the same feature, risk, horizon and
  threshold constants. Automated tests compare the MetaTrader model schema and
  important MQL5 source expressions against this contract.

## Explicit, intended differences

| Difference | Reason |
|---|---|
| Strategy/model ID | `prod_brain_trend_002` selects the MT model; `oanda_brain_trend_001` selects the OANDA model. |
| Data and indicator values | Each broker must use its own feed and candle construction. |
| Trained trees | Models are independently trained; only their rules and feature schema are shared. |
| Order protocol | MetaTrader sends an MQL5 deal; OANDA sends a REST market FOK order with attached stop and target. |
| Duplicate identity | MetaTrader uses magic/history checks; OANDA uses a deterministic client order ID plus broker lookup. |

## Important exception: the copied MQL5 live code conflicts with its trainer

The current MQL5 order code sets both stop and target from the **current H4
ATR**, while the MetaTrader label generator and the shared Python label logic
use the **closed H1 signal ATR**. These definitions cannot both be inherited.

The OANDA path intentionally follows the owner's H1 instruction and the
MetaTrader training contract. Therefore it is not literally identical to the
current MQL5 live stop-distance lines. If the deployed MetaTrader EA is meant
to follow the same canonical strategy, its copied and deployed Profile 5 order
code should later be changed to closed H1 ATR and recompiled in MetaTrader.

## MetaTrader temporary switches and inconsistencies found

- Profile 5 declares crisis, squeeze, extreme-R, fixed-RR, dynamic-risk,
  max-risk-points and trailing-multiplier inputs. Most are unused or calculate
  a guard whose blocking return is commented out. They are not active strategy
  parameters and must not be copied into OANDA as if they were active filters.
- Profile 5 first checks frequency with default magic `9383401`, then the outer
  strategy loop checks profile magic `11`, but actual orders use `97383401` or
  `96383401`. Those two frequency checks do not identify the real order.
- `CanPlaceNewTrade` does use the real request magic and prevents another open
  position or pending order for the same side magic.
- The main loop permits entry when `OrdersTotal() + PositionsTotal() <= 10`, so
  it can create an eleventh exposure. This looks like an off-by-one error.
- The global risk check caps calculated stop exposure at 15% of account
  balance. It is account-level execution policy, not model/candidate logic.
- The Profile 5 hybrid guard says 5% and 600 points, but its `return` is
  commented, so it does not block an order. The later 15% portfolio guard is
  the effective risk check.
- Inactive older strategy profiles remain commented and do not affect current
  Profile 5 candidate generation.

## Remaining operational gaps before order-enabled parity

The OANDA candidate, feature and model-selection flow now matches the canonical
rule contract. Full account-execution parity is not complete:

- OANDA does not yet calculate total stop-loss exposure in account currency and
  apply MetaTrader's 15% portfolio gate.
- OANDA does not yet enforce the MetaTrader account-wide order/position count
  rule or the same-magic open-position rule using open-trade state.
- OANDA uses a finite 1,500-candle indicator warm-up by default, while
  MetaTrader handles can use more terminal history. The formulas and seeds now
  match MT5; the longer warm-up makes any remaining start-of-history influence
  negligible before the final 50-bar decision window.
- Runtime entry occurs on the first polling cycle that sees the completed H1
  signal, whereas historical OANDA labels assume the next H1 opening quote.
  Process start phase and network latency therefore affect live entry price.
- The current OANDA H1 model failed its release gate and remains a research
  artifact. Order submission must remain disabled until an approved model and
  the account-risk controls are in place.

These are execution and deployment gaps, not hidden changes to the shared
candidate or feature rules. They must be completed and practice-tested before
the direct OANDA route is considered equivalent for order-enabled operation.

## Aligned-indicator re-evaluation — 2026-09-07

Profile 5 was rebuilt from the unchanged 2015–2026 OANDA candle archive after
Python adopted MetaTrader's standard EMA, `iATR`, and `iADX` calculations. The
new artifacts use the explicit `mt5-standard-v1` contract and 1,500 bars of
causal history. The previous 320-bar/Wilder lineage was not overwritten.

| 2021–2026 expanding walk-forward | OANDA bid/ask exits | MetaTrader-style single-price control |
|---|---:|---:|
| Test candidates | 3,549 | 3,549 |
| Selected trades at threshold 0.50 | 1,605 | 1,619 |
| Win rate | 37.01% | 38.91% |
| Profit factor | 0.783 | 0.849 |
| Net result | -328.5 ATR | -223.5 ATR |
| Maximum drawdown | 329.0 ATR | 253.0 ATR |
| ROC AUC | 0.497 | 0.499 |
| Profitable annual folds | 0 of 6 | 1 of 6 |

The definitive evaluation uses expanding annual walk-forward folds, purges the
48-hour outcome window at each boundary, and also purges the chronological
early-stopping split. The spread-aware ungated baseline had profit factor
0.774. The model improves this only to 0.783 and has below-random AUC. Raising
the threshold to 0.60 left 69 trades with profit factor 0.624; the apparently
positive 0.70 result contains only ten trades and is not credible evidence.
Indicator alignment changes the conclusion from “possible implementation
mismatch” to “the current eight-feature model has no demonstrated
out-of-sample edge on OANDA data.”

The H3 Profile 5 branch was also regenerated under the aligned indicator
contract. Its fixed 1.5-ATR stop, 2-ATR target, 48-H3-bar baseline declined from
PF 0.992 to 0.974 across the same 2,021 candidates. The uncapped RSI runner is
still mildly positive before full costs (recent PF 1.017). With a maximum of one
concurrent position it produces recent PF 1.104 under the predefined moderate
cost stress and PF 1.089 under the stored current-rate financing stress. This
is weaker than the pre-alignment evidence: the financing-stressed development
period is below break-even at PF 0.982, full-history PF is only 1.032, and the
annual-bootstrap net-ATR interval still crosses zero (-8.8 to +14.0). It remains
research-only; previous forward calibration and release-gate reports must be
regenerated before any promotion decision.

## OANDA-native Profile 5 v2 research boundary

The parity contract above continues to describe the frozen legacy/v1 path. A
separate `oanda-profile5-v2.0` experiment now keeps the same Profile 5 entry and
label rules while replacing the legacy eight-feature schema with 34 causal,
direction-aligned OANDA features. A second research variant adds nine
cross-currency features from six independently downloaded OANDA pairs.

Both variants use expanding annual walk-forward tests, purge training labels
whose 48-hour outcome windows overlap validation or test periods, and compare
a shallow XGBoost model with logistic and constant-probability baselines. Both
failed the research release gate on 2026-09-06: XGBoost aggregate AUC remained
about 0.495, while logistic AUC was 0.509 without and 0.511 with cross-currency
context. Neither v2 model, schema, or threshold is registered in the OANDA
runtime. This isolation is intentional: a research failure must not silently
change MetaTrader parity or broker execution.

## Regression procedure

Run the Python test suite after any Profile 5, snapshot, feature, model-loader,
or OANDA training change. A change to an MQL5 trigger, magic, model schema, ATR
policy, threshold or cadence should intentionally update the canonical
constants, this audit, and its parity tests in the same review.
