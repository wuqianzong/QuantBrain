# MetaTrader and OANDA broker architecture

QuantBrain supports two deliberately different broker paths. They share Python
rule and inference infrastructure, but never broker data or trained models.

## Architecture

```text
MetaTrader path (preserved)
MQL5 market data + Profile 5 candidate -> socket bridge -> QuantBrain decision
                                                    -> MQL5 order execution

OANDA path (new)
OANDA candles -> Python indicators + Profile 5 candidate -> QuantBrain decision
             -> broker-neutral order intent -> OANDA REST order execution

OANDA rule-based path (new)
OANDA candles -> Python Profile 1/2 rules -> shared 73834/63834 exit families
             -> broker-neutral order lifecycle -> OANDA REST execution
```

The existing MQL5 EA remains the source of truth for MetaTrader market access
and order execution. Its packet format and active behavior are unchanged. The
Python OANDA Profile 5 H1 scaffold normalizes OANDA candles and quotes, creates
the Bollinger breakout candidate, and sends its H1/H4 context into an
independently trained OANDA model such as `oanda_brain_trend_001`. No current
OANDA Profile 5 model is approved for execution.

For the OANDA route, a Profile 5 candidate anchors its 1.5× stop and 2.0× target
to the ATR of the closed H1 signal candle. H4 remains part of the model's market
context and feature calculation, but it does not determine the order distance.

## Broker data lineage is mandatory

Indicator values are not expected to match between MetaTrader and OANDA. Price
feeds, candle construction, volume, spread, and trading sessions can differ.
Every production pipeline must keep one unbroken broker-specific lineage:

```text
MetaTrader data -> MetaTrader features -> MetaTrader-trained model -> MetaTrader orders
OANDA data      -> OANDA features      -> OANDA-trained model      -> OANDA orders
```

QuantBrain may share indicator algorithms, feature definitions, candidate rules,
risk-policy interfaces, and model-serving infrastructure. It must not share
training observations or silently apply a model trained from one broker's data
to another broker. The OANDA service therefore requires
`QB_OANDA_MODEL_PATH`; there is no fallback to the MetaTrader model.

Shared Python code lives under `quantbrain/`:

- `domain.py`: broker-neutral candles, quotes, order intents, and results.
- `market/`: indicator calculations and legacy-compatible snapshots.
- `strategies/profile5.py`: the H1 candidate and risk-rule contract.
- `strategies/rule_based_trend.py`: broker-neutral Profile 1/2 entry rules.
- `strategies/rule_based_trend_exits.py`: shared `73834`/`63834` dynamic exits.
- `brokers/`: MetaTrader compatibility and OANDA REST adapters.
- `services/oanda_trader.py`: the direct OANDA decision/execution loop.
- `services/oanda_rule_based_trend.py`: the Profile 1/2 entry and shared-exit
  OANDA loop, including persistent MACD/position state.

The old inactive MQL5 strategies remain archived in the MetaTrader adapter and
are not silently enabled or rewritten. Profiles 1 and 2 now have an independent
Python/OANDA runtime. This does not re-enable their commented MQL5 entry calls.
The Python runtime preserves their H4 frequency clock, stateful M5/M15 MACD
crossover gate, dynamic M30/H4 scope, legacy magic identities, Profile 2 GTD
limit orders, and the shared rule-based exits.

The detailed Profile 5 source comparison, canonical parameter table, known
MQL5 inconsistencies, and remaining execution gaps are recorded in
`profile5-metatrader-oanda-parity.md`.

For the complete current runtime wiring, switch semantics, P1/P2 automatic
exit behavior, P5 status, and operational evidence, see the
[Python-enabled OANDA strategy pipeline](python-oanda-strategy-pipeline.md).

## Safe OANDA workflow

1. Create an OANDA practice account and API token.
2. Copy `.env.example` to `.env` and fill in the practice credentials. Never
   commit `.env` or an API token.
3. Load those variables in the shell, install the project, and run one cycle:

   ```bash
   set -a
   source .env
   set +a
   python -m pip install -e .
   python -m quantbrain.services.oanda_trader --once
   ```

4. Set `QB_OANDA_MODEL_PATH` to a model trained from OANDA-derived features.
5. Keep `QB_ENABLE_ORDER_SUBMISSION=false` while validating signal, indicator,
   model, price precision, sizing, stop-loss, and take-profit behavior. An approved
   signal will be reported as `DRY_RUN_APPROVED` without creating an order.
6. For practice execution only, change `QB_ENABLE_ORDER_SUBMISSION=true`.

To shadow Profiles 1 and 2 and their rule-based exits instead of Profile 5,
run one dry cycle with:

```bash
python -m quantbrain.services.oanda_rule_based_trend --once
```

The service reads `QB_RULE_*` settings from `.env.example`. It defaults to
practice, bid candles, 1,000 fixed units, and no order submission. In dry-run
mode it evaluates existing managed trades and reports proposed entries, stop
replacements, targets, or closes without mutating the account. Trade identity
is carried in OANDA client extensions so the intentional `73834`/`63834`
exit-family routing survives the broker translation.

Order and replacement prices are rounded from OANDA's account-specific
`displayPrecision`. Position age is counted from the actual OANDA H4 candle
boundaries, including its daily-alignment offset and daylight-saving changes.
On a non-hedging OANDA account, a second rule-family entry is blocked while a
managed Profile 1/2 trade or order exists; otherwise an opposite order could
net against a position and destroy the magic-family ownership used by exits.

The old rules express profit thresholds in USD. The OANDA service converts the
account-home unrealized P/L back to USD using OANDA's current gain/loss
conversion factors before applying those thresholds. This preserves the rule
unit, but changing feeds, spreads, financing, netting behavior, and fills means
that identical performance is not assumed.

The default API endpoint is OANDA practice, the default candle component is bid
(`B`), and order submission is disabled. The OANDA training dataset and model
must use the same selected candle component; it is not chosen to reproduce a
MetaTrader value.
A live endpoint with order submission additionally requires:

```text
QB_LIVE_TRADING_CONFIRMATION=I_UNDERSTAND_LIVE_ORDERS
```

## Shared schema and broker-specific values

Python can reproduce the current MQL5 field names and known legacy semantics,
including the SMA values carried in `ema_50` and `ema_100`, EMA carried in
`lwa_240`, and the shift-100 candle values carried as `recent_high` and
`recent_low`. These must not be “corrected” without retraining or validating the
model because they are part of its effective input contract. Sharing a field
definition does not imply that its numeric value should match across brokers.

The same rule applies to MACD. The retained EA calls MetaTrader `iMACD` and
`iOsMA` with fast 10, slow 21, signal 7, and close price. MetaTrader's signal
line is a simple moving average of the EMA-difference line. The shared Python
snapshot follows that exact calculation. Broker candles still differ, so the
numeric MACD values are broker-specific even when their algorithm is shared.

The shared Python indicator engine also follows MetaTrader's first-price EMA
seed, rolling-simple-average `iATR`, and EMA-based standard `iADX`. This is
intentional: `iADXWilder` and Wilder ATR are different algorithms even when the
displayed period is 14. OANDA and MetaTrader will still differ in candle
boundaries, bid/ask history, broker spread, volume, instrument naming,
supported unit precision, and execution rules. Validate each route against its
own stored broker data and model-training pipeline. Before production use,
perform a sustained OANDA practice-account shadow run. A successful unit test
is not evidence of strategy profitability.

## Extending to another broker

Implement the broker interface in `quantbrain/brokers/base.py`, translate native
market data into `Candle` and `Quote`, and translate `OrderIntent` into the
broker's order format. Strategy code and inference should not import a broker
SDK or depend on broker-specific response fields.

Profile 1/2 currently use configurable fixed units. Future production execution
must obtain account-specific unit limits at decision time and pass them through
the broker-aware calculator described in
[OANDA home-currency risk sizing](oanda-risk-sizing.md). Fixed units are not an
acceptable production risk policy. `OrderIntent` supports a missing
take-profit so uncapped strategies can submit a protective stop without
silently restoring the obsolete +2 ATR target.

## Structured operational logs

The OANDA service writes newline-delimited JSON to `logs/quantbrain.jsonl` and,
by default, mirrors the same records to the console. The file rotates at 10 MB
and retains 10 archives. Each record has UTC `timestamp`, `level`, `logger`, and
`event` fields plus event-specific data.

The main event families are:

- `system.*`: startup, ready state, configuration failures, and fatal failures.
- `broker.request.*`: sanitized API route, method, request ID, and duration.
- `market.*`: candle coverage, quote/spread, and prepared H1/H4 context.
- `signal.*`: candidate direction, signal price, stops, target, and units.
- `inference.*`: strategy, calculated feature values, probability, threshold,
  verdict, and inference duration.
- `order.*`: safety blocks, client order ID, broker order/fill ID, and outcome.
- `trading.cycle.*`: a complete cycle's status and total duration.
- `performance.account.snapshot`: balance, NAV, unrealized and cumulative P/L,
  margin, exposure counts, peak NAV, and drawdown.
- `performance.transaction.*`: new OANDA transactions, realized P/L, financing,
  commissions, and opened/reduced/closed trade identifiers.

Use `cycle_id` to follow one polling cycle and `correlation_id` or
`client_order_id` to follow one signal through inference and execution. Tokens,
authorization headers, passwords, and similarly named secret fields are
redacted. Account IDs are also removed from logged API paths. Full candle arrays,
API headers, raw order responses, and model files are deliberately not logged.

Logging is configured with:

```text
QB_LOG_DIR=logs
QB_LOG_LEVEL=INFO
QB_LOG_CONSOLE=true
QB_LOG_MAX_BYTES=10485760
QB_LOG_BACKUP_COUNT=10
QB_PERFORMANCE_POLL_SECONDS=300
QB_PERFORMANCE_STATE_PATH=logs/oanda_performance_state.json
```

The small performance state file remembers the last processed OANDA transaction
and peak NAV across restarts. On its first run it starts at the account's current
transaction ID instead of importing the account's entire historical ledger.
Thereafter, transaction polling records only new activity. A monitoring failure
is logged but does not block the strategy's next market decision.

For example, these commands show rejected decisions or the history of one
signal without requiring a special log-analysis service:

```bash
grep '"status":"REJECTED_BY_BRAIN"' logs/quantbrain.jsonl
grep '"correlation_id":"qb-p5-' logs/quantbrain.jsonl
```

For a compact operational and performance report across the current and rotated
logs, run:

```bash
python -m quantbrain.services.log_report
```

The report includes cycle outcomes, model approval rate and average latency,
realized P/L and costs from new transactions, the latest account/drawdown
snapshot, and error counts grouped by event. Set `QB_LOG_CONSOLE=false` or run
the trader with `--no-console` for quiet background operation; the JSONL audit
trail and performance monitoring continue normally.
