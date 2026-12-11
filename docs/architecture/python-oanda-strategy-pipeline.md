# Python-enabled OANDA strategy pipeline

## Purpose and authority

This is the operating map for the Python side of QuantBrain's OANDA route. It
is intended to let a future maintainer answer four questions before changing
anything:

1. Which strategies can submit an OANDA practice order?
2. Which data, indicators, models, and exits belong to each strategy?
3. What remains automatic when an entry switch is turned off?
4. Which files and logs prove what the system actually did?

The [strategy catalog](../strategy-catalog.md) remains the authority for
research and promotion status. This document is the authority for runtime
wiring and operations. A class or model existing in the repository does not
mean it is approved or connected to execution.

## Non-negotiable boundary

The shared asset is strategy logic, not broker observations or models:

```text
MetaTrader data -> MetaTrader indicators/features -> MetaTrader model -> MT orders
OANDA data      -> OANDA indicators/features      -> OANDA model      -> OANDA orders
```

MetaTrader and OANDA will not produce identical candles or indicator values.
The Python indicator implementation deliberately aligns calculation parameters
and recursion with MetaTrader where a migrated rule depends on them, but OANDA
strategies still consume OANDA data and must be evaluated on OANDA execution.

## Current runtime map

| Family | Python entry | Exit policy | Console | Can reach OANDA orders? | Current role |
|---|---|---|---|---|---|
| Profile 1 | `RuleBasedTrendEntries.profile1()` | `UptrendExitFamily` (`73834`) | Yes | Yes, when switches are on | Migrated rule strategy (supports optional Strict-Child Slot 2 add-on via `RuleBasedAddonConfig`) |
| Profile 2 | `RuleBasedTrendEntries.profile2()` | `DowntrendExitFamily` (`63834`) | Yes | Yes, when switches are on | Migrated rule strategy (supports optional Strict-Child Slot 2 add-on via `RuleBasedAddonConfig`) |
| Profile 5 H1 | `Profile5QuantBrainStrategy` plus model inference | Fixed 1.5-ATR stop, 2-ATR target in current direct path | No | Code path exists, but no approved OANDA model is registered | Rejected research/runtime scaffold; do not activate |
| Profile 5 H3 | Frozen H3 Bollinger breakout in `oanda_h3_shadow.py` | 1.5-ATR stop plus uncapped 0.5-ATR RSI checkpoints | Yes | No; the service has no order mutation path | Orderless forward research collector |
| P1/P2 exits reused by P5 | Not applicable | Proposed statistical hand-off to `73834`/`63834` families | No | No | Future experiment, not implemented |

That last row is important: Profile 5 does **not** currently hand a position to
the legacy P1/P2 exit families. The earlier design idea remains valid research,
but a future agent must not claim it is active without implementing an explicit
state transition, magic-family identity, replay, and practice verification.

## End-to-end architecture

```text
Browser on 127.0.0.1
        |
        | validated controls; no OANDA credential in browser
        v
Practice control console
  quantbrain.services.control_console
        |
        +---- Rule worker -------------------------------------------+
        |     OANDA M5/M15/M30/H4 bid candles + quote               |
        |          -> MetaTrader-aligned snapshots                   |
        |          -> automatic management of existing P1/P2 trades |
        |          -> P1/P2 entry evaluation                         |
        |          -> broker-neutral OrderIntent                     |
        |          -> OANDA REST adapter -> practice account         |
        |                                                            |
        +---- H3 shadow worker --------------------------------------+
              OANDA M15 bid/ask candles                              |
                   -> exact UTC H3 aggregation                        |
                   -> paper entry/stop/RSI checkpoint ledger          |
                   -> no broker order method                          |
                                                                     |
OANDA account summary, open trades, pending orders, transactions <---+
```

The console is a supervisor, not a passive settings page. Do not run the
standalone P1/P2 or H3 loops at the same time as the console. Duplicate loops
would waste API calls and complicate order and log diagnosis.

## Shared market and indicator contract

The rule worker builds a normalized snapshot for each of M5, M15, M30, and H4.
It uses completed history with 1,500 candles by default so recursive indicators
converge before the decision window. The legacy contract includes:

- MACD fast EMA 10, slow EMA 21, and 7-period **SMA** signal;
- first-price EMA seeding, matching the current MetaTrader calculation;
- standard rolling `iATR(14)` True Range average;
- standard EMA-based `iADX(14)`, not `iADXWilder`;
- the legacy snapshot field names and trend summaries consumed by the original
  rule logic;
- dynamic scope selection between M30 and H4 while H4 remains the coarse trend
  timeframe.

Do not replace these with library defaults without a parity test. In
particular, an EMA MACD signal, SMA-seeded EMA, Wilder ATR, or Wilder ADX changes
the strategy even when the displayed period number is the same.

## Profile 1: rule-based uptrend

### Identity and inputs

- Strategy: `rule_profile_1_uptrend`
- OANDA tag: `oanda_rule_profile_1`
- Legacy magic: `73834`
- Entry side/order: buy market
- Entry timeframes: M5 and M15 confirmation, dynamic M30/H4 scope, H4 regime
- Default base units: 1,000
- Console controls: portfolio entry switch plus pair-specific order units and exit threshold scale

### Preserved behavior

The Python rule keeps the original coarse H4 trend filters, stateful M5/M15
MACD-cross state, recent processed-candle trend, RSI bounds, moving-average and
ADX/DI conditions. Its initial stop is the larger of 1.5 H4 ATR and the legacy
minimum price distance. Its initial target preserves the legacy absolute price
distance. These are inherited rules, not newly optimized OANDA parameters.

The broker adapter rounds prices using OANDA instrument metadata and applies
the configured units only after the broker-neutral decision exists.

## Profile 2: rule-based downtrend

### Identity and inputs

- Strategy: `rule_profile_2_downtrend`
- OANDA tag: `oanda_rule_profile_2`
- Legacy magic: `63834`
- Entry side/order: sell market or GTD limit, depending on the preserved setup
- Entry timeframes: M5 and M15 confirmation, dynamic M30/H4 scope, H4 regime
- Default base units: 1,000
- Console controls: portfolio entry switch plus pair-specific order units and exit threshold scale

### Preserved behavior

Profile 2 retains the original downtrend gates, RSI ranges, MACD-cross state,
moving-average relationships and the two pullback-limit branches. A limit entry
has a finite OANDA GTD expiry derived from the legacy duration. Its initial stop
is 1.5 H4 ATR and its target retains the legacy absolute price distance.

When Profile 2 is switched off, matching pending entries are cancelled if
practice execution is enabled. Turning a strategy off must not leave an old
entry order waiting to fill.

## Automatic P1/P2 exit management

Exit management runs before new entry evaluation on every rule-worker cycle.
It is automatic while the console process is running.

- `UptrendExitFamily` owns the `73834` family.
- `DowntrendExitFamily` owns the `63834` family.
- Rules can close immediately or replace broker-side stop-loss/take-profit
  orders.
- Profile 2's maximum-profit and maximum-loss observations persist across
  restarts in the rule state file.
- Account-home unrealized P/L is converted to the legacy USD-equivalent rule
  unit using current OANDA home-conversion factors before evaluation.
- Position age is calculated in H4 bars from the broker's open timestamp.
- Action reasons such as momentum, initialization, trend/RSI reversal and
  uncertainty are retained in the structured log and console activity feed.

The broker-neutral `magic_matches_family()` supports first-five-digit prefix
routing, preserving the original intent that multiple entries may share an
exit family. The OANDA runtime now applies the same prefix rule when parsing
trade identity and selecting the exit family, including longer child magic
values such as `7383401` and `638348`.

Profile 2 retains its original `Init`, momentum/trending, `Exit`, and `Unct`
(uncertain) branches. The uncertain branch applies the legacy stop and target
formula directly; it has no statistical RSI or MACD-histogram transition.
Rejected statistical experiments and their frozen results remain documented
in [the P1/P2 exit-overlay study](p1p2-exit-overlay-study.md), but are not part
of the runtime strategy.

### Approved exit-port differences

Python intentionally uses fractional H4 age in the three Profile 2 expressions
corresponding to MQL5's `currentPositionBarPass/10` and `/100`. MQL5 truncates
those integer divisions; Python evaluates `bars / 10` and `bars / 100`
continuously. A frozen four-panel replay found fractional aging ahead by
2.37 R in aggregate, with only 2-4 changed matched trades per panel and no
statistically persuasive paired difference. Fractional division is therefore
the official Python/OANDA behavior, not a migration defect. The research
harness retains `mql_integer_bar_division` solely to reproduce the comparison.

Two other broker-adapter differences are allowed: Python safely handles a
zero ADX denominator or a missing processed-candle fallback, and its roughly
60-second polling is not tick-synchronous with MetaTrader. These do not alter
the normal-path exit formulas.

Magic routing is not an allowed difference. Both the pure exit engine and the
OANDA adapter route any numeric magic beginning with `73834` to the uptrend
family and any beginning with `63834` to the downtrend family. Entry-profile
identity and exit-family identity remain separate concepts.

### What “off” means

The P1/P2 switch controls **new entries**. It does not abandon open risk:

- off profile: no new candidate can create an order;
- off profile: its pending entry orders are cancelled;
- open position: its exit family continues to run;
- console process stopped: Python dynamic exits stop running, although the
  latest stop/target already accepted by OANDA remains broker-side.

This is why console status reports entry state separately from worker health.
`ENTRY OFF · WORKER HEALTHY` is a valid and intentional condition.

## Profile 5 H1 Python/OANDA path

The direct H1 service is `quantbrain.services.oanda_trader`. Its candidate rule
is the fresh Bollinger Band 20/2 close crossing on a completed H1 candle. Risk
uses the same closed signal candle's H1 ATR:

- stop loss: 1.5 H1 ATR;
- take profit: 2.0 H1 ATR;
- research label horizon: 48 H1 bars;
- context: H4;
- model input: eight legacy features under the registered OANDA strategy ID.

The service requires `QB_OANDA_MODEL_PATH` and verifies model registration at
startup. It must never fall back to a MetaTrader model. The aligned OANDA model
failed purged walk-forward validation (PF 0.783 and AUC 0.497) and is not
approved. Consequently, the H1 route is deliberately absent from the strategy
console. Adding a model path is not the same as promotion approval.

## Profile 5 H3 orderless shadow

The H3 collector is a different strategy contract, not a timeframe switch on
the H1 model. It:

- downloads OANDA M15 bid/ask candles;
- aggregates exact 12-candle UTC H3 buckets;
- applies the fresh Bollinger 20/2 breakout rule to OANDA H3 bid data;
- records bid/ask-aware paper entry prices;
- uses a protective 1.5 H3 ATR stop;
- removes the fixed 2-ATR cap in its runner;
- at each newly crossed +0.5 ATR checkpoint, evaluates 30 M15 RSI(14) values
  with the frozen directional one-sided statistical rule;
- records every raw checkpoint window and decision in the restart-safe ledger.

The H3 broker is always constructed with order submission disabled, and the
service contains no submit, replace, close or cancel call. Its console switch
starts or pauses **paper collection only**. Historical cross-market failures
still block promotion; the shadow is collecting operational evidence, not
silently trading.

## Console controls and truth model

Start [the Mac launcher](../../Start%20QuantBrain%20Console.command), or load
`.env` and run:

```bash
python -m quantbrain.services.control_console
```

Open `http://127.0.0.1:8765`. Never open the HTML file as `file://`.

The console has independent controls:

1. **Allow new entries**: instance-local permission for new P1/P2 entries.
2. **P1/P2 entry switch**: eligibility for that profile's new entries.
3. **Pair order units/exit threshold scale**: independent, validated values with no portfolio-level scaling.
4. **H3 shadow switch/polling**: orderless collection controls.

A P1/P2 order requires the instance entry switch, the profile entry switch,
valid market criteria, and every frequency/exposure safeguard. Switches save
immediately. **Run now** requests a cycle and never changes entry eligibility.

The console displays the OANDA account alias, masked account ID, environment,
currency, balance, NAV and exposure counts. Demo and live run as isolated
processes on separate ports and runtime directories. Both bind only to loopback.
The browser receives a short-lived local control token but never receives the
OANDA API token.

## One rule-worker cycle

The sequence in `OandaRuleBasedTrendTrader.run_once()` is:

1. Fetch and normalize OANDA M5/M15/M30/H4 market context and quote.
2. Load persisted MACD-cross and per-trade exit state.
3. Fetch current OANDA open trades and pending orders.
4. Cancel pending entries belonging to disabled profiles.
5. Evaluate the appropriate automatic exit family for every recognized trade.
6. Evaluate enabled P1 and P2 entries.
7. Enforce H4 frequency and OANDA non-hedging/exposure safeguards.
8. Emit a dry-run action or submit the OANDA order for this instance.
9. Persist changed crossover/profit/exit state atomically.
10. Log per-profile outcomes, risk-management counts, action reasons and cycle
    identity.

Common entry outcomes are `ENTRY_DISABLED`, `CRITERIA_NOT_MET`,
`ENTRY_BLOCKED`, and `ENTRY_ACTION_CREATED`. An action created in dry-run mode
is not an OANDA order.

## State, audit and logs

| Path | Purpose | Commit? |
|---|---|---|
| `.env` | OANDA account ID/token and local environment | Never; Git ignored |
| `logs/strategy_control.json` | Current console switches and parameters | No; local runtime state |
| `logs/strategy_control.audit.jsonl` | Every console change with revision/digest | No; local audit |
| `logs/oanda_rule_based_state.json` | MACD crosses, trade profit tracking, last exit H4 bar | No; preserve across restarts |
| `logs/oanda_h3_shadow_state.json` | H3 paper positions, trades, checkpoints and coverage | No; preserve across restarts |
| `logs/oanda_h3_shadow_state.audit.jsonl` | Hash-chained H3 state journal | No; preserve with state |
| `logs/quantbrain.jsonl` and rotations | Persistent structured operations and decisions | No; retain operationally |
| `artifacts/` | Reproducible research data, models and reports | No by default; manifests/results may be reviewed separately |

The console's in-memory activity feed is bounded and resets on restart. The
structured JSONL log is the durable trace. Use cycle ID, client order ID and
broker order ID to follow a decision. Account paths are sanitized and secret
fields are redacted.

## Execution and safety invariants

- Each process is fixed to one explicit OANDA environment and isolated runtime directory.
- Live starts entry-disarmed and requires a server-side confirmation plus unit cap.
- Its new-entry execution state is persisted and audited.
- Execution permission changes occur only between complete strategy cycles.
- OANDA client order IDs make restarted signal processing idempotent.
- Non-hedging accounts allow only one open/pending exposure through this rule
  worker; future portfolio expansion requires a new reviewed policy.
- Broker-side stop and target prices are submitted with every new P1/P2 entry.
- Unknown trades and magic identities are ignored rather than guessed.
- Turning entry off never disables protection for an existing recognized
  position.
- Do not run duplicate console/standalone strategy processes.
- Live entry units cannot exceed the configured server-side cap.

## Verification evidence

The causal OANDA EUR/USD replay from 2020-01-01 through 2025-10-31 used
spread-aware M5 bid/ask execution, 0.1 pip slippage per side and conservative
stop-first same-bar handling:

| Result | P1 | P2 | Combined |
|---|---:|---:|---:|
| Trades | 130 | 107 | 237 |
| Win rate | 38.46% | 34.58% | 36.71% |
| Profit factor | 1.703 | 1.468 | 1.598 |
| Net at 1,000 units, before financing | +$207.24 | +$111.11 | +$318.35 |

The stored MetaTrader comparison has PF 1.665 across 362 trades. Similar
economics support the migration, but the event-count difference means this is
not tick parity. Disabling dynamic exits in the OANDA control replay increased
maximum drawdown from $45.63 to $103.71 and average holding time from 62.7 to
299.5 hours while reducing net profit to $293.37.

On 2026-09-07, the running practice console was also reconciled directly with
OANDA account `Primary`: P1/P2 and practice execution were enabled, recent
cycles reported `CRITERIA_NOT_MET`, and both the broker and local logs reported
zero open trades, pending orders and order-related transactions. This is an
operational check, not evidence of future profitability.

## Files future agents should read first

- `quantbrain/strategies/rule_based_trend.py` — P1/P2 entry decisions and magic
  constants.
- `quantbrain/strategies/rule_based_trend_exits.py` — shared dynamic exits.
- `quantbrain/services/oanda_rule_based_trend.py` — OANDA lifecycle and state.
- `quantbrain/services/control_console.py` — practice supervisor and API.
- `quantbrain/control.py` — validated persistent switches and audit.
- `quantbrain/strategies/profile5.py` — H1 candidate and risk contract.
- `quantbrain/services/oanda_trader.py` — standalone H1 inference/execution
  scaffold.
- `quantbrain/services/oanda_h3_shadow.py` — orderless H3 collector.
- `quantbrain/strategies/profile5_h3_exit.py` — frozen H3 RSI checkpoint exit.
- `quantbrain/brokers/oanda.py` — OANDA REST translation and mutation gates.
- `research/oanda_rule_based/backtest.py` — P1/P2 causal replay.
- `research/oanda_profile5/README.md` — P5 experiment lineage and rejection
  evidence.

## Change checklist

Before changing this pipeline:

1. Identify the broker, strategy ID, timeframe, data component and magic
   family being changed.
2. Decide whether the change affects shared rules, broker translation, model
   lineage, runtime controls or research only.
3. Preserve the MetaTrader indicator contract where the migrated rule depends
   on it.
4. Add deterministic unit tests and a broker-lifecycle regression test.
5. Re-run the causal OANDA replay for entry or exit changes.
6. Test observation mode before enabling practice orders.
7. Verify the console activity, JSONL result and OANDA account agree.
8. Update the strategy catalog and this document; never silently promote a
   rejected P5 model or research-only H3 collector.
