# Dual OANDA console instances

## Result

QuantBrain uses one reviewed codebase and two isolated operating instances:

| Instance | OANDA endpoint | Default URL | Configuration | Runtime data |
|---|---|---|---|---|
| Demo | `practice` | `http://127.0.0.1:8765` | `.env.demo`, falling back to `.env` | Existing `logs/` paths |
| Live | `live` | `http://127.0.0.1:8766` | `.env.live` | `runtime/live/` |

The production pair parameter file may be shared. Strategy controls are not:
each instance has its own account assignment, P1/P2 and pair entry switches,
parameter overrides, audit journal, strategy state, performance cursor and
logs. Changing a demo switch cannot change the live process.

## Process and account model

Each process connects to exactly one OANDA environment and manages one selected
subaccount. Its API token can discover the accounts authorized at that endpoint.
Changing the selected subaccount is allowed only while the current subaccount
has no open trades or pending orders. This preserves the rule that every open
position is managed by the process and state that created it.

Demo and live can run together because they use different ports, control files,
locks and log directories. An advisory lock prevents a second worker from using
the same runtime directory. The UI and every structured log record identify the
instance and environment. Live forward-ledger account hashes include the OANDA
environment, preventing a practice and live account identifier from colliding,
while practice keeps its historical hash for ledger continuity.

## Entry and exit permissions

The console execution switch controls **new entries only**. The broker write
path remains available so recognized open P1/P2 trades continue to receive
stop, target, close and pending-order management when entries are disabled.
Pair and profile switches follow the same rule: they stop that entry source
without abandoning existing positions.

Every live process starts with new entries disabled, even if its last persisted
state was enabled. Enabling live entries requires all three server-side values:

```text
QB_LIVE_TRADING_ALLOWED=true
QB_LIVE_TRADING_CONFIRMATION=I_UNDERSTAND_LIVE_ORDERS
QB_LIVE_MAX_ORDER_UNITS=1000
```

The unit cap is checked again at order construction. An entry larger than the
cap is recorded as `ENTRY_BLOCKED` and never reaches OANDA. Starting a live
console without the first two values is supported for account and position
inspection; its UI cannot enable new entries.

## Credential boundary

OANDA account IDs and tokens are read from the instance environment file and
remain in the Python process. They are never returned by `/api/status`, written
to logs, or accepted by the browser. `.env`, `.env.demo` and `.env.live` are Git
ignored. The tracked files in `config/` contain placeholders only.

The `OANDA_ENVIRONMENT` setting is explicit because OANDA practice and live use
different API hosts. A token alone does not safely identify which endpoint the
operator intends to use.

## Starting the instances

The existing launcher remains a demo alias. On macOS, use:

```text
Start QuantBrain Demo.command
Start QuantBrain Live.command
```

Prepare live configuration once:

```bash
cp config/quantbrain-live.env.example .env.live
chmod 600 .env.live
```

Add the live account ID and live token to `.env.live`. Leave
`QB_LIVE_TRADING_ALLOWED=false` for the first connection and confirm the alias,
currency, positions, pair configuration and log directory at port 8766. Set the
two live-entry guard values only when the instance is ready to submit entries.

Stopping one Terminal process affects only that instance. Existing broker-side
stops remain at OANDA, but dynamic exit evaluation resumes only after its owning
instance restarts.

## Operational evidence

Demo records retain their current locations for continuity. Live records use
`runtime/live/quantbrain.jsonl` and
`runtime/live/oanda_forward_ledger.jsonl`. Records contain `instance_id`,
`environment`, and a collision-safe `account_key`, so analysis can keep
demo and real results separate even after files are copied into one dataset.

Use one process per runtime directory. Do not run a standalone P1/P2 service
against an account already managed by a console instance.
