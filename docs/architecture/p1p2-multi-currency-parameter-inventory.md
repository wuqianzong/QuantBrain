# P1/P2 multi-currency parameter inventory

Date: 2026-09-27

Scope: the active Python/OANDA P1/P2 path in `rule_based_trend.py`,
`rule_based_trend_exits.py`, `snapshots.py`, and
`oanda_rule_based_trend.py`, checked against the legacy MQL5 entry source.
This inventory lists behavioral parameters, including embedded constants and
structural choices. Array offsets, enum values, magic identifiers, and arithmetic
identities are listed separately when they affect portability; they are not all
appropriate optimization dimensions.

## Conclusion

P1/P2 is currently a EUR/USD strategy with a partly instrument-relative shell.
ATR multiples, RSI, ADX, and price/indicator comparisons are broadly portable.
Raw price distances and account-currency profit thresholds are not. The previous
portability replay confirms that a single volatility multiplier is insufficient:
GBP/USD improved slightly but insignificantly, while AUD/USD became worse.

Before running multiple pairs, runtime identity must be scoped by instrument.
Current persistent MACD state is keyed only by timeframe, last exits only by magic,
frequency checks only by magic, and client order IDs omit the instrument. Multiple
pairs sharing the same process/state path can block or contaminate one another.

Recommended ownership classes:

- **GLOBAL:** strategy definition; freeze across pairs initially.
- **PAIR:** market conventions, costs, price-scale normalization, session behavior.
- **PAIR_PROFILE:** P1 and P2 may need different calibration on the same pair.
- **PORTFOLIO:** cross-pair risk and correlated currency exposure.
- **LEGACY:** compatibility behavior; document and freeze rather than optimize.

Sensitivity grades:

- **Critical:** unsafe or economically inconsistent if copied unchanged.
- **High:** likely to change trade economics/frequency materially by pair.
- **Medium:** dimensionless, but distributions and session structure vary by pair.
- **Low:** primarily strategy identity or engineering behavior.

## 1. Mandatory pair and execution parameters

| Parameter | Current default/behavior | Unit | Owner | Sensitivity | Recommendation |
|---|---:|---|---|---|---|
| `instrument` | `EUR_USD` | symbol | PAIR | Critical | One configured instance per pair initially |
| pip size | inferred outside P1/P2; EUR/USD research assumes `0.0001` | price/pip | PAIR | Critical | Read broker `pipLocation`; never infer JPY rules from decimal count |
| display precision | broker metadata | decimals | PAIR | Critical | Keep broker-derived |
| tick/lot/unit precision and minimum | broker metadata, but active P1/P2 sizing uses fixed units | units | PAIR | Critical | Validate before order creation |
| `units`, P1/P2 override | `1000`, optional per profile; submitted directly | base units | PAIR_PROFILE | Critical | Replace fixed units with stop-risk sizing or explicitly calibrate per pair |
| `exit_threshold_scale`, P1/P2 override | `1.0`; independent of order size | account-currency exit threshold scale | PAIR_PROFILE | Critical | Calibrate per pair/account currency without changing exposure |
| quote/home conversion | live OANDA conversion | conversion factor | PAIR | Critical | Required for comparable P&L and risk |
| spread/slippage policy | live bid/ask; no strategy spread cap | pips/ATR | PAIR | High | Add pair/session spread admission and stressed fills |
| financing/carry | excluded from P1/P2 decisions | annual rate / charge day | PAIR_SIDE | High for long holds | Include in backtests and net performance |
| candle price | bid (`B`) | price component | PAIR/feed | Medium | Freeze per experiment and match live feed |
| poll interval | 60 seconds | seconds | GLOBAL/runtime | Low–Medium | Preserve completed-bar semantics; do not tune for alpha |
| candle fetch count | 1500; minimum 260 | bars | GLOBAL/runtime | Low | Engineering sufficiency, not alpha |
| state path | one JSON path | path | PAIR/runtime | Critical | Key every state item by instrument or use distinct state files |
| strategy/magic identity | P1 `73834`, P2 `63834` | identifier | PAIR_PROFILE/runtime | Critical | Use instrument-aware identity while preserving family routing |
| client order ID | `qb-rbt-p{profile}-{H4 stamp}` | identifier | PAIR_PROFILE/runtime | Critical | Include normalized instrument |
| maximum concurrent trades | account hedging behavior controls it | count | PORTFOLIO | Critical | Explicit per-pair and aggregate caps |
| currency exposure cap | none | risk/NAV by currency | PORTFOLIO | Critical | Limit clustered USD/EUR/AUD exposures |

`quantbrain/risk.py` contains broker-aware stop-risk sizing, including conversion,
margin, unit precision, broker limits, and a slippage buffer. The active P1/P2 order
path does not call it. That is the natural sizing foundation for multi-currency.

For a newly opened production trade, `units` is now the exact submitted size.
`exit_threshold_scale` changes only the account-currency profit thresholds used by
the exit family. Changing the scale while a trade is open changes its exit thresholds
without resizing the trade. P2 retains a legacy mismatch: its peak is stored as
`profit / exit_threshold_scale`, while its discount formula compares that normalized
peak with raw profit. Treat that formula as a separate research target.

## 2. Timeframe, sampling, and state-machine parameters

| Parameter | Default | Used by | Owner | Sensitivity |
|---|---:|---|---|---|
| trade timeframe | M5 | entry crossover/recent trend; exit context | GLOBAL initially | Medium |
| comparison timeframe | M15 | fine entry and exit triggers | GLOBAL initially | Medium |
| candidate scope | M30 and H4 | RSI/scope filter | GLOBAL initially | Medium |
| trend timeframe | H4 | coarse entry, stops, exits | GLOBAL initially | Medium |
| scope EMA periods | 25/50/200/240 | M30/H4 scope selection | GLOBAL initially | Medium |
| scope shift | 2 | completed scope values | LEGACY | Low |
| scope rule | transition if 25/50 and 200/240 slopes disagree; M30 wins last | scope | LEGACY | Medium |
| output buffer | 50 bars | processed candles/trend summaries | LEGACY | Medium |
| warm-up minimum | 260 bars | longest indicator | runtime | Low |
| historical reference shift | 100 bars (single candle, not an extreme) | snapshot | LEGACY | Medium |
| entry evaluation | each polling cycle using current snapshot | entries | GLOBAL/runtime | Medium |
| frequency window | H4 | one same-profile admission per current H4 under existing rules | PAIR_PROFILE | High |
| MACD cross persistence | retained when no new clause assigns state | entries | LEGACY | Medium |
| market-crossover shift | 1, excluding forming bar | entries | GLOBAL | Medium |
| P1 market intent TTL | nominal 960 minutes; unused by OANDA market order | entry | PAIR_PROFILE | Low live / Medium replay |
| P2 market intent TTL | nominal 960 minutes | entry | PAIR_PROFILE | Medium |
| P2 limit TTL | 4,800 minutes (80 hours) | entry | PAIR_PROFILE | High |
| H4 bars-open thresholds | 3, 8, 18; plus age/10 and age/100 | exits | PAIR_PROFILE | High |

Timeframes are part of the strategy hypothesis. They should remain global during the
first portability round. If they are optimized independently for every pair, the
effective search space becomes too large to distinguish pair adaptation from fitting.

## 3. Indicator construction parameters

These affect all M5/M15/M30/H4 snapshots.

| Indicator/field | Actual construction | Owner | Pair sensitivity | Notes |
|---|---|---|---|---|
| `ma_5` | SMA(close, 5) | GLOBAL | Medium | Fine entry and exit triggers |
| `sma_25` | SMA(close, 25) | GLOBAL | Medium | Entry trend, scope, exits |
| `ema_50` | **SMA(close, 50)** | LEGACY | Medium | Name is intentionally misleading |
| `ema_100` | **SMA(close, 100)** | LEGACY | Medium | Name is intentionally misleading |
| `ema_200` | EMA(close, 200) | GLOBAL | Medium | P2 limit and exit regimes |
| `lwa_240` | **EMA(close, 240)** | LEGACY | Medium | Long regime anchor |
| RSI | RSI(close, 14) | GLOBAL initially | Medium | Threshold distributions may vary |
| MACD | EMA 10 minus EMA 21 | GLOBAL initially | Medium–High | Pair/session response can vary |
| MACD signal | SMA(MACD, 7), not EMA | LEGACY contract | Medium–High | Changing it changes cross timing |
| MACD histogram | main minus signal | derived | Medium–High | Used in entry regimes |
| ADX/+DI/-DI | MT5-standard ADX, 14 | GLOBAL initially | Medium | Absolute ADX/DI gates may vary |
| Bollinger/IBB | SMA 20, population SD, 2.0 deviations | GLOBAL initially | Medium | Used heavily in exit targets |
| ATR | simple rolling TR, 14 | GLOBAL initially | Medium | Main price-scale normalizer |
| applied price | close; ADX/ATR also use high/low | GLOBAL | Low | Keep consistent across feeds |

### MACD crossover sub-parameters

| Parameter | Default | Owner | Sensitivity | Meaning |
|---|---:|---|---|---|
| fast/slow/signal | 10/21/7 | GLOBAL initially | Medium–High | Special legacy MACD contract |
| processed-candle lookback | 3 on M5 and M15 | GLOBAL initially | Medium | Window size derives from third processed candle |
| shift | 1 | GLOBAL | Medium | Ignore forming bar |
| average-difference threshold | 0.0 in MQL5; Python behavior is equivalent to no threshold | GLOBAL initially | High if nonzero | Must be ATR/pip normalized if enabled per pair |
| down-slope override | average main < signal and slope < 0 | LEGACY | Medium | Can label down without a discrete cross |
| trend override | downward MACD trend => potential top; upward => potential bottom | LEGACY | Medium | Evaluated after ordinary cross and can override it |

### Trend-group and processed-candle parameters

Each indicator receives five legacy direction/slope summaries over the last 50 values:

| Group index | Inclusive positions in the 50-bar buffer | Approximate length | Use |
|---:|---|---:|---|
| 0 | 47–49 | 3 | dominant entry/exit short trend |
| 1 | 46–48 | 3 | lagged short trend |
| 2 | 35–48 | 14 | occasional/latent context |
| 3 | 10–49 | 40 | legacy context |
| 4 | 0–48 | 49 | legacy context |

Direction is majority up/down changes; ties are uncertain. `processed_candles` merge
contained candles, then locate recent top/bottom extrema. The containment algorithm,
three-group crossover lookback, extrema comparison, and strict/equal comparisons are
behavioral parameters, but should be frozen as legacy structure initially.

TopBottomWarning (`tbw_*`) is currently disabled in the snapshot builder: numeric
arrays are zero and trend arrays default to UPWARD. Therefore `ibb_multiplier=1.0`
is validated but unused, TBW-derived trigger thresholds reduce to their fixed floors,
and apparent TBW conditions do not carry pair-specific information today.

## 4. Shared fine entry parameters

Both profiles require the same directional conjunction, mirrored by side:

- M5 MACD state is UP/POTENTIAL_BOTTOM for P1, DOWN/POTENTIAL_TOP for P2.
- M15 MACD state has the same directional requirement.
- M5 recent processed-candle trend must agree.
- M15 SMA25 trend and MACD-histogram trend must agree.
- M15 MACD must be above/below its signal.
- M15 SMA5 must be above/below SMA25.

These are Boolean structural gates rather than numeric thresholds. Their effective
sensitivity comes from the indicator periods, trend windows, crossover lookback,
timeframes, and strict inequality behavior. Treat the conjunction as GLOBAL in the
first portability test; tune individual gates only through predeclared ablations.

## 5. Profile 1 entry parameters

Profile 1 is long-only.

| Block | Parameter/default | Unit/type | Owner | Sensitivity |
|---|---|---|---|---|
| H4 final RSI | 30 to 68 inclusive | RSI | PAIR_PROFILE candidate | Medium |
| direction prerequisite | +DI[-2] > -DI[-2] | relation | GLOBAL | Medium |
| momentum | histogram group 0 upward OR MACD > signal for offsets 1,2,3 | rule/lookback | GLOBAL | Medium |
| above-regime anchor | SMA50 >= EMA240 | relation | GLOBAL | Medium |
| above-regime -DI floor | > 10 | DI | PAIR_PROFILE candidate | Medium |
| above branch A | MACD > 0; SMA50 trend group 0 upward; MACD trend group 0 upward | relation | GLOBAL | Medium |
| above branch B | SMA100 not upward; +DI trend upward; histogram[-2] > 0; MACD trend upward | relation | GLOBAL | Medium |
| below-regime anchor | SMA50 < EMA240 | relation | GLOBAL | Medium |
| below RSI ceiling | RSI[-2] < 50 | RSI | PAIR_PROFILE candidate | Medium |
| distance from candle shift 3 low | <= 1.5 ATR[-2] | ATR multiple | PAIR_PROFILE candidate | Medium |
| below branch | SMA100 upward OR recovery conjunction | rule | GLOBAL | Medium |
| equality guards | ask != SMA25 and SMA50 != EMA240 | exact equality | LEGACY | Low |
| initial stop | max(1.5 H4 ATR, 0.003) | ATR / raw price | PAIR_PROFILE | **Critical** |
| take profit | entry + 0.05 | raw price | PAIR_PROFILE | **Critical** |
| order type | market | category | GLOBAL initially | Medium |
| nominal expiry | 960 | minutes | PAIR_PROFILE | Low live |

For non-JPY pairs, `0.003` is 30 pips and `0.05` is 500 pips. For a standard
JPY quote, the same raw values are 0.3 pip and 5 pips. Raw price values cannot be
shared across both conventions.

## 6. Profile 2 entry parameters

Profile 2 is short-only.

| Block | Parameter/default | Unit/type | Owner | Sensitivity |
|---|---|---|---|---|
| potential-uptrend veto | SMA25 < EMA240 and SMA25 > SMA50 | relation | GLOBAL | Medium |
| M15 RSI | 30 to 100 | RSI | PAIR_PROFILE candidate | Medium |
| dynamic-scope RSI | 30 to 100 | RSI | PAIR_PROFILE candidate | Medium |
| H4 RSI | 32 to 75 | RSI | PAIR_PROFILE candidate | Medium |
| long-term regime guard | price below H4 EMA200 when enabled | Boolean | PAIR_PROFILE | High |
| direction prerequisite | +DI[-2] < -DI[-2] | relation | GLOBAL | Medium |
| momentum branch | histogram trend down OR MACD below signal twice + RSI > 40 + MACD trend down + bid < EMA240 | mixed | PAIR_PROFILE candidate | Medium |
| up-regime +DI floor | > 10 | DI | PAIR_PROFILE candidate | Medium |
| IBB lower trend veto | group 1 not downward | direction | GLOBAL | Medium |
| down-regime DI spread | -DI[-2] - +DI[-2] <= 13 | DI points | PAIR_PROFILE candidate | Medium–High |
| downtrend alternative | SMA25 trend down OR MACD signal < 0.1 ATR OR bid > EMA240 | relation / ATR ratio | PAIR_PROFILE candidate | Medium |
| uptrend pullback RSI | > 40 or > 50 depending SMA100 branch | RSI | PAIR_PROFILE candidate | Medium |
| limit branch A zone | bid within ±1.0 ATR of EMA200 and SMA100 > EMA240 | ATR | PAIR_PROFILE | High |
| limit branch A offset | bid + 1.5 ATR | ATR | PAIR_PROFILE | High |
| limit branch B | IBB middle group 1 upward; SMA50 > EMA240; ADX[-2] < 22 | mixed | PAIR_PROFILE | High |
| limit branch B offset | bid + 0.5 ATR | ATR | PAIR_PROFILE | High |
| limit expiry | 4,800 | minutes | PAIR_PROFILE | High |
| fallback order | market; nominal expiry 960 | category/minutes | PAIR_PROFILE | Medium |
| initial stop | entry + 1.5 H4 ATR | ATR | PAIR_PROFILE | Medium |
| take profit | entry - 0.02 | raw price | PAIR_PROFILE | **Critical** |

The limit rules are likely pair-sensitive because mean reversion speed, spread,
session gaps, and trend persistence differ. The prior EUR/USD analysis found only
16 P2 limit fills in one comparison, so the branch has limited evidence and should
not receive a large pair-specific search grid.

## 7. Exit parameter inventory

The exits are asymmetric by family. They are the most complex and overfit-prone
part of the strategy. The following table consolidates every meaningful numeric
constant; repeated Boolean indicator relations are summarized after it.

### Shared and profit-state constants

| Parameter | Values/default | Owner | Sensitivity | Function |
|---|---|---|---|---|
| exit evaluation activation | reason exists OR profit >= 3×`exit_threshold_scale` OR profit <= 0 | PAIR_PROFILE | **Critical** | Decides whether exit engine acts |
| trigger profit floors | 2×, 4×, 10× | PAIR_PROFILE | **Critical** | Divergence/reversal triggers |
| momentum/runner profit caps | 4×, 5×, 10×, 15×, 20× | PAIR_PROFILE | **Critical** | Branch selection |
| TBW profit floor | max(abs(TBW)/3 × risk, 4×risk) | LEGACY/PAIR_PROFILE | Critical if TBW restored | Currently resolves to 4× |
| P2 peak/loss rounding | profit/risk to 2 decimals | LEGACY | Medium | Stateful trail decisions |
| P2 drawdown trigger | max profit >= 15, retain < 80%, age > 8 H4 bars | PAIR_PROFILE | High | Exit-mode switch |
| P2 max-profit age cap | 20 × (1 + H4 bars/100) | PAIR_PROFILE | High | Momentum eligibility |
| P2 exit-profit age level | 15 × risk × (1 + H4 bars/100) | PAIR_PROFILE | High | Exit mode |
| bar division mode | Python fractional; MQL integer is research-only | LEGACY | Medium | Changes P2 age behavior |
| `ibb_multiplier` | 1.0, unused | remove/fix | None currently | Dead parameter |

These thresholds are account-currency profit, not true initial-risk multiples.
At 1,000 EUR/USD units, the defaults behave approximately like 30/40/100/150
pips for 3/4/10/15. With another pair, conversion rate, base units, pip size, and
stop distance change their meaning. This is the single largest hidden portability
problem after raw price targets.

Only same-direction trigger clauses are active for current P1/P2 entries: P1 routes
BUY positions through the uptrend family and P2 routes SELL positions through the
downtrend family. The functions retain opposite-side clauses because the exit
families can be shared by other legacy entries. Those clauses and their thresholds
are part of the family inventory but dormant for current P1/P2.

### Uptrend-family (P1) exit constants

| Block | Constants | Owner | Sensitivity |
|---|---|---|---|
| momentum ADX range | 10 < ADX[-2] < 60 | PAIR_PROFILE candidate | Medium |
| overbought transition | RSI 70 crossings; later ceiling 75 | PAIR_PROFILE candidate | Medium |
| negative-DI gates | 3, 5, 5.5, 6, 9, 10 | PAIR_PROFILE candidate | Medium–High |
| strong ADX branch | ADX > 50 | PAIR_PROFILE candidate | Medium |
| dynamic -DI threshold | 9 - ADX/10 | PAIR_PROFILE candidate | Medium |
| normalized MACD strength | MACD[-2] > 0.5 ATR[-2] | PAIR_PROFILE candidate | Medium |
| early/late bars | <=3, <=8, <=18 H4 bars | PAIR_PROFILE | High |
| stop distances | entry - 1.5 ATR; SMA25; recent candle/group lows | PAIR_PROFILE | Medium–High |
| momentum target | IBB middle + 6 ATR | PAIR_PROFILE | High |
| initial target | SMA25 + **0.05 raw price** | PAIR_PROFILE | **Critical** |
| runner target | IBB upper + 6 ATR × max(DI coefficient, 0.5) | PAIR_PROFILE | High |
| IBB extension trigger | extension/ATR > 1 | PAIR_PROFILE candidate | Medium |
| trigger RSI levels | 30, 35, 65, 70, 75 | PAIR_PROFILE candidate | Medium |

### Downtrend-family (P2) exit constants

| Block | Constants | Owner | Sensitivity |
|---|---|---|---|
| momentum ADX | >=20 or rising; always <60 | PAIR_PROFILE candidate | Medium |
| oversold transition | RSI 30 crossings | PAIR_PROFILE candidate | Medium |
| RSI branch levels | 25, 30, 35 | PAIR_PROFILE candidate | Medium |
| positive-DI gates | 3, 5, 10 | PAIR_PROFILE candidate | Medium–High |
| dynamic +DI threshold | 10 - round(ADX)/10 + H4 bars/10 | PAIR_PROFILE candidate | Medium–High |
| normalized MACD strength | -MACD[-2] > 0.5 ATR[-2] | PAIR_PROFILE candidate | Medium |
| price progress | entry - current > 1.5 ATR | PAIR_PROFILE | Medium |
| MA distance | SMA25 - current < 6 ATR | PAIR_PROFILE | Medium |
| early bars | <=8 H4 bars | PAIR_PROFILE | High |
| stop distances | entry + 1.5 ATR; max(SMA25,SMA50)+1 ATR; recent candle/group highs | PAIR_PROFILE | Medium–High |
| momentum target | SMA25 or IBB middle - 6 ATR | PAIR_PROFILE | High |
| init MACD absolute floor | MACD >= **0.0001 raw price** | PAIR_PROFILE | **Critical** |
| initial target | SMA25 - **0.02 raw price** | PAIR_PROFILE | **Critical** |
| exit targets | IBB lower - 3 ATR × DI coefficient; fallback IBB lower - 3 ATR | PAIR_PROFILE | High |
| exit mode | RSI <25 with histogram reversal, +DI <3 with reversal, ADX >60, or profit/peak rules | PAIR_PROFILE candidate | Medium–High |
| IBB extreme score | profit/risk × normalized extension > 3.5; profit <10× | PAIR_PROFILE | High |
| TBW average split | 5 | LEGACY | None today (TBW zeros) |
| trigger RSI levels | 30, 65, 70, 75 | PAIR_PROFILE candidate | Medium |

### Structural exit relations

The exit trigger families additionally compare price with prior candle highs/lows,
SMA5/SMA25/SMA50/SMA100/EMA200/EMA240, IBB bounds, MACD vs signal, indicator trend
groups 0/1, and direction-dependent DI coefficients:

- P1 coefficient: `(+DI - -DI) / (+DI + -DI)`; runner floor 0.5.
- P2 coefficient: `(-DI - +DI) / (+DI + -DI)`; no positive floor in one target.
- Several trigger assignments are sequential, so a later true clause overwrites the
  earlier reason. This ordering is a legacy behavioral parameter.
- Stops can be replaced repeatedly; broker stop/precision restrictions are pair
  constraints even when the strategy formula is dimensionless.

## 8. Parameters that should be pair-managed first

The future pair configuration should expose these before any RSI/MACD tuning:

```text
pairs.<instrument>.market
  pip_size, display_precision, spread_limit, slippage_stress, financing_model

pairs.<instrument>.risk
  risk_fraction_per_trade, maximum_pair_risk, maximum_currency_risk

pairs.<instrument>.profile1
  enabled, target_atr_or_pips, minimum_stop_atr_or_pips,
  exit_profit_unit, market_intent_ttl

pairs.<instrument>.profile2
  enabled, target_atr_or_pips, limit_offset_atr[2], limit_ttl,
  exit_profit_unit, market_intent_ttl

pairs.<instrument>.overrides   # locked by default
  rsi_thresholds, adx_di_thresholds, macd_periods,
  crossover_lookback, bar_age_thresholds, exit_atr_multiples
```

Use either pips or ATR ratios in configuration, never anonymous raw price values.
Convert to broker price units at decision time. Express exit profit state in true
initial-risk `R` using executable price and actual position size. If compatibility
requires legacy account-currency behavior, name it explicitly and maintain a
separate reference-size state.

## 9. Parameters to keep global initially

Freeze these for the first multi-pair study:

- M5/M15/M30/H4 topology and dynamic scope rule.
- MA 5/25/50/100/200/240 definitions, including legacy SMA/EMA semantics.
- RSI/ATR/ADX period 14 and Bollinger 20/2.
- MACD 10/21/7 and SMA signal contract.
- Processed-candle grouping and five trend-group windows.
- Fine-entry Boolean conjunction.
- Profile direction: P1 long, P2 short.
- Completed-bar shift and causal execution rules.

Only unlock a global block if several pairs show the same failure mechanism. A
separate MACD triplet, RSI period, every RSI boundary, every ADX boundary, every
ATR multiple, and every bar-age threshold per pair creates far more degrees of
freedom than the trade counts can support.

## 10. Existing portability evidence

The repository already tested a simple pair volatility scale
`median H4 ATR(pair) / median H4 ATR(EUR/USD)` on 2020–2025 data. It scaled
P1/P2 raw targets, the P1 stop floor, and the legacy coupled
`risk_multiplier` (represented by `exit_threshold_scale` after the sizing split).

| Pair | Scale | Unscaled trades / PF / net R / t | Scaled trades / PF / net R / t |
|---|---:|---|---|
| GBP/USD | 1.3058 | 247 / 1.050 / +7.07 / 0.30 | 246 / 1.087 / +12.11 / 0.50 |
| AUD/USD | 0.9051 | 227 / 0.905 / -13.04 / -0.60 | 227 / 0.887 / -15.50 / -0.71 |

The exact PF definition above is gross positive R divided by gross negative R,
recomputed from the saved ledgers. An older report prints slightly different PF
figures from a different metric helper, but the conclusion is unchanged. Direct
volatility scaling failed the predeclared requirement that both pairs improve and
one reach about t=1.5. AUD/USD P1 was previously identified as the weak component,
while AUD/USD P2 was positive. Pair-by-profile enablement is therefore a legitimate
parameter, but it needs forward/holdout evidence.

## 11. Calibration order

1. Make state, frequency control, identifiers, and risk limits instrument-aware.
2. Replace raw `0.003`, `0.05`, `0.02`, exit `+0.05/-0.02`, and MACD `0.0001`
   with named pip/ATR-normalized fields while preserving an EUR/USD legacy preset.
3. Separate size risk from exit profit scale; replay true-R exit state alongside
   the frozen legacy reference-size state.
4. Establish frozen baselines per pair and per profile with real bid/ask costs,
   financing, and equal initial risk.
5. Calibrate only price/risk/TTL blocks first. Use broad, predeclared grids and
   leave-year-out evaluation.
6. Test profile enablement per pair. Then, only if diagnostics support it, unlock
   one indicator block at a time: thresholds, then bar ages, then indicator periods.
7. Select a portfolio using currency-factor exposure and simultaneous drawdown,
   rather than summing isolated pair backtests.

Every reported candidate should include trade count, net R, profit factor, M5
mark-to-market drawdown, tail-winner retention, yearly/profile stability, cost and
financing stress, and the complete number of tried configurations.

## 12. Non-tuning constants and compatibility controls

- Magic prefixes `73834`/`63834`, profile numbers 1/2, strategy tags, and reason
  strings are identity/routing fields. They require pair-aware namespaces, not
  statistical calibration.
- Bid/ask side selection, stop-first intrabar convention, broker precision, and
  causal bar closure are execution contracts. Test alternative execution assumptions
  as stress cases, not as pair alpha parameters.
- MQL5 `basicSL=0.002` is an EA-wide legacy input but current P1/P2 entries calculate
  their stops directly and do not use it.
- MQL5 order deviation is 10 points. The Python/OANDA path does not expose the same
  parameter; fill-bound/slippage policy should be modeled explicitly per venue.
- Disabled/commented parameters and unused `ibb_multiplier` should not enter an
  optimizer until their runtime effect is restored and covered by tests.

The implementation prerequisite is now complete. The active trader accepts a strict,
versioned pair registry, injects the selected entry/exit/snapshot blocks, and isolates
state and broker exposure by instrument. See `p1p2-multi-currency-runtime.md` for the
runtime contract and deployment switch. The EUR/USD preset remains the default when
the registry is absent.

For exit valuation, the live service passes `quote.bid` as `current_price` for both
sides to preserve MQL behavior. A sell's executable close is normally ask, so spread
can shift trigger timing and P&L at exactly the point where pair liquidity differs.
Keep legacy bid valuation as a compatibility preset and stress/test executable-side
valuation per pair before changing it.
