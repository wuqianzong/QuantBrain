# OANDA Operations and Troubleshooting Runbook

## Scope

This runbook covers the direct OANDA service. It is designed for quiet,
long-running demo and live operation with enough evidence to analyze strategy
performance and reconstruct failures later.

## Preconditions

- Use an OANDA practice account first.
- Use a model trained exclusively from OANDA-derived features.
- Confirm the model's broker, instrument, candle component, timeframe, feature
  schema, and training code revision.
- Keep order submission disabled until dry-run behavior has been reviewed.

Copy `.env.example` to `.env` and provide at least:

```text
OANDA_ACCOUNT_ID=...
OANDA_API_TOKEN=...
OANDA_ENVIRONMENT=practice
QB_OANDA_MODEL_PATH=/absolute/path/to/oanda-model.json
QB_ENABLE_ORDER_SUBMISSION=false
QB_LOG_CONSOLE=false
```

Do not commit `.env`.

Load the file into the current shell before starting the service:

```bash
set -a
source .env
set +a
```

## Start and stop

### Isolated demo and live strategy consoles

The local web console manages the migrated Profile 1/2 runtime and the
Profile 5 H3 orderless shadow collector from one screen. It displays the OANDA
account alias, masked account ID, currency, balance, NAV, open trades, pending
orders, execution mode, and the latest worker health.

Start demo with the existing `.env` or a dedicated `.env.demo`:

```bash
set -a
source .env
set +a
./Start\ QuantBrain\ Demo.command
```

Open `http://127.0.0.1:8765`. To run live at the same time, copy
`config/quantbrain-live.env.example` to `.env.live`, add the live credentials,
and run `Start QuantBrain Live.command`. Live defaults to port 8766 and
`runtime/live/`. Both consoles bind only to loopback. OANDA credentials remain
inside the Python service and are never returned to the browser.

On macOS, double-click `Start QuantBrain Demo.command` or
`Start QuantBrain Live.command`. The old `Start QuantBrain Console.command`
remains a demo shortcut. Keep each Terminal window running while using its
console. Do not open `quantbrain/console_static/index.html` itself: that creates
a browser `file://` page, which cannot connect to the protected API. If the
static file is opened accidentally, it displays these launch instructions and
does not issue API requests.

The available controls are:

- P1/P2 OANDA account: choose an account authorized by that instance's token and endpoint for the
  shared rule worker. The menu shows each subaccount's alias, home currency,
  masked ID, and availability.
- Profile 1 and Profile 2: portfolio-wide switches enable or disable new
  entries; each pair/profile independently sets exact order units and exit
  threshold scale.
- Entry execution: independently allow or block new broker entries for every
  enabled rule strategy. This switch is always visible beside the
  execution-mode status.
- Profile 5 H3 shadow: enable or disable paper tracking and set its polling
  interval.
- Run now: request an immediate cycle for the relevant shared worker.

Profile 1 and Profile 2 intentionally share one market-data and exit-management
worker. Turning one off blocks new entries and cancels that profile's pending
entry orders. Any already-open position continues to receive its `73834` or
`63834` exit management; disabling entries must never abandon protective risk
management.

Demo controls persist in `logs/strategy_control.json`; live controls default to
`runtime/live/strategy_control.json`. Every change is appended to the matching
audit journal. Neither file contains credentials. The
first start defaults every entry strategy to off, so review the displayed
account before enabling one.

Changing the P1/P2 account requires the currently assigned account to have no
open trades and no pending orders. A successful change automatically disables
new entries and selects an account-specific strategy state file. This
keeps exit state, MACD crossover history, and frequency controls isolated
between subaccounts. P1 and P2 cannot be assigned to different accounts because
their combined portfolio contract enforces one managed position per pair.

OANDA calls the REST account model **v20**. If a newly created subaccount is
listed but marked unavailable, the current personal access token cannot read
its account summary. Generate a new practice token in OANDA after creating the
subaccount, replace `OANDA_API_TOKEN` in `.env`, and restart the console. Never
paste or commit the token. Confirm that the new account appears as connected
before selecting it or enabling practice orders.

The audited **Allow new entries** switch does not disable protective exit
management. A live process starts with entries off on every restart. It can
enable them only when `.env.live` contains the exact server-side confirmation,
the live allow flag, and a positive maximum-order-unit cap documented in
[Dual OANDA console instances](../architecture/dual-oanda-console-instances.md).

Strategy switches save immediately when clicked. Each pair editor saves its
own parameters with **Save pair parameters**. Each card reports two independent states,
for example `ENTRY ON · WORKER HEALTHY`: entry state says whether new trades
are eligible, while worker health only says the latest evaluation completed
without an operational error. **Run now** performs an immediate evaluation; it
never changes the entry switch.

Every editable pair parameter has an information button. It opens an embedded
manual with the parameter's purpose, the effect of increasing or decreasing it,
a numerical example, and whether the change applies to new entries or existing
positions. Read this help before changing an unfamiliar parameter; exit settings
take effect on the next management cycle for positions that are already open.

The **Live activity** panel shows the newest strategy work first: cycle starts,
per-profile entry outcomes, selected M30/H4 scope, market timestamp, open
positions checked by the exit engine, order/exit actions, shadow progress, and
errors. Each strategy card also summarizes its most recent result. This feed is
bounded and resets when the console restarts; the same completed-cycle details
and action reasons are retained in `logs/quantbrain.jsonl` for long-term trace
and debugging.

The **Live activity** feed records successful forward-ledger captures with the
hashed account key, last OANDA transaction ID and number of attributed open
trades. A capture failure appears there as `performance_monitor ERROR` even if
strategy evaluation is still running. The same health fields are available in
`/api/status` under `performance_monitor`. Treat such an error as a release-gate
failure because a trading cycle can remain healthy while its performance
evidence is incomplete.

P1/P2 forward evidence is appended to the instance's
`oanda_forward_ledger.jsonl`. On the first run for each subaccount, the
monitor backfills available OANDA transactions from transaction ID 1. Thereafter
it stores the last transaction ID and open-trade attribution in an
account-specific `oanda_performance_state*.json` file. Account identifiers in
the ledger are collision-safe one-way hashes; API tokens and raw account IDs are never stored.
Switching subaccounts selects the matching state automatically, so USD and SGD
histories cannot advance one another's transaction cursor.

Every five minutes the ledger records account NAV, drawdown, margin and exposure,
plus a mark for each open trade with unrealized P/L, financing, stop, target,
units, pair, profile and exact parameter hash. Entry and exit transactions add
fill price, signed entry slippage, realized P/L, financing, commission, exit
reason and the parameter snapshot in force when the entry was created. Positive
signed slippage is adverse for both buys and sells. The ordinary rotating
`quantbrain.jsonl` logs remain the detailed decision trace; the forward ledger
is append-only so it survives normal log rotation.

Generate the combined operational and forward-performance report with:

```bash
python -m quantbrain.services.log_report
```

Use `--compact` for machine-readable one-line JSON or `--forward-ledger PATH`
to inspect a copied ledger. The report deduplicates transaction IDs after an
interrupted write, separates results by hashed account, pair and P1/P2 profile,
and reports the instance and environment along with net P/L after recorded costs, profit factor, win rate, realized
drawdown, entry slippage, observed open-trade adverse/favorable excursion,
parameter hashes and the largest monitoring gap. See
[P1/P2 forward-performance ledger and release review](../architecture/p1p2-forward-performance-ledger.md)
for the schema and the evidence required before enabling a real account.

Run at most one console or standalone Profile 1/2 service for each account.
Demo and live consoles may run together because their accounts, ports, state,
locks and logs are isolated. The console is itself the strategy supervisor;
starting duplicate loops would waste API calls and make operational diagnosis
needlessly ambiguous.

### Frozen H3 portfolio shadow

The H3 EUR/USD plus USD/JPY forward gate uses a separate service with no order
submission implementation. It does not require a model because the frozen H3
entry is currently deterministic.

Run one read-only market-data cycle:

```bash
python -m quantbrain.services.oanda_h3_shadow --once
```

Run continuously with JSONL logs only:

```bash
python -m quantbrain.services.oanda_h3_shadow --no-console
```

For a durable Mac collector that starts at login and is restarted if the
process exits, install the checked-in LaunchAgent:

```bash
cp ops/launchd/com.quantbrain.oanda-h3-shadow.plist \
  "$HOME/Library/LaunchAgents/com.quantbrain.oanda-h3-shadow.plist"
launchctl bootstrap "gui/$(id -u)" \
  "$HOME/Library/LaunchAgents/com.quantbrain.oanda-h3-shadow.plist"
```

Check it with `launchctl print "gui/$(id -u)/com.quantbrain.oanda-h3-shadow"`.
To stop and remove it, first run `launchctl bootout` against the installed
plist, then move that plist out of `~/Library/LaunchAgents`. The repository
copy is the reviewed source and should remain version-controlled. The wrapper
never prints credentials and the service itself cannot submit orders.

Its restart-safe ledger is `logs/oanda_h3_shadow_state.json`. Preserve this
file throughout the forward gate. It records open and closed paper positions,
overlap/stale-signal skips, signal inputs, bid/ask entry spread, and every RSI
checkpoint decision together with the raw RSI window needed for independent
replay. It also records synchronized M15 portfolio marks, successful-cycle
coverage, interruptions, and sanitized operational errors. The service
reconstructs the research H3 bars from exact
12-candle UTC M15 buckets; it does not use OANDA's configurable native H3 daily
alignment.

Every state replacement also appends a sequence-numbered SHA-256 record to
`logs/oanda_h3_shadow_state.audit.jsonl`. The release report verifies every
link and requires the current state digest to equal the journal head. Preserve
the state and audit journal together. The hash chain detects inconsistent
edits, corruption, and ordinary one-file rollback; it is not a substitute for
an independent off-machine backup or a cryptographic timestamp authority.

Continuous mode loads the full recovery window once, then merges a small
overlapping M15 tail on later cycles. If the incremental tail no longer
overlaps the cache, the service records a warning and performs a full refresh.
The default five-minute cycle detects completed M15 bars and H3 entries within
the ten-minute stale-signal limit without repeatedly downloading the full
history.

Generate the forward-gate report with:

```bash
python -m quantbrain.services.oanda_h3_shadow_report
```

The report is written to
`artifacts/oanda_profile5_h3/reports/shadow_forward_report.json`. It measures
continuous successful-cycle time and resolved-trade progress, estimates P&L
using the daily captured side-specific financing schedule plus modeled
slippage, independently replays every checkpoint, computes synchronized
mark-to-market drawdown at 0.25% stop risk per instrument, and explicitly
reports whether the ledger is eligible for practice review. A collector gap
over 15 minutes resets the six-month coverage clock; merely retaining an old
state file never accrues forward-test time. Trades, checkpoints, P&L, and
drawdown that began before a reset are excluded from the replacement window.

After the collector captures a new financing-rate regime, refresh the
historical sensitivity report with:

```bash
python -m research.oanda_profile5.h3_financing_stress
```

The analysis consumes the newest daily rates in the shadow state and reports
the adverse-rate level at which the historical PF falls below 1.05 or net P&L
falls below zero. It is a release-review input and never places or closes an
order.

The shadow service always constructs its broker with order submission disabled
and contains no call to submit, close, modify, or cancel an OANDA order. The
normal `QB_ENABLE_ORDER_SUBMISSION` setting has no effect on it.

See [OANDA H3 portfolio release gates](oanda-h3-release-gates.md) before
starting or evaluating the forward run.

### Existing H1 model route

Run one diagnostic cycle:

```bash
python -m quantbrain.services.oanda_trader --once
```

Run continuously without console output:

```bash
python -m quantbrain.services.oanda_trader --no-console
```

Stop the foreground process with `Ctrl-C`. Process supervision and automatic
restart should be added only after practice behavior is stable; repeated crashes
must remain visible rather than being hidden by an infinite restart loop.

## Operating modes

| Configuration | Meaning |
|---|---|
| Practice + orders disabled | Market access, features, decisions, and performance monitoring; no new orders |
| Practice + orders enabled | Full practice execution |
| Live + orders disabled | Live-feed observation only; use sparingly and intentionally |
| Live + orders enabled | Requires explicit live confirmation and a separately approved release |

An approved dry-run signal produces `DRY_RUN_APPROVED`. This is evidence that
the model approved an intent, not evidence that an order was placed.

## Logs and persistent monitoring

The current and rotated logs are:

```text
logs/quantbrain.jsonl
logs/quantbrain.jsonl.1
logs/quantbrain.jsonl.2
...
```

The state file `logs/oanda_performance_state.json` preserves peak NAV and the
last processed transaction ID. Do not routinely delete it. Deleting it starts a
new monitoring baseline and does not import the account's complete old history.

Every polling cycle has a `cycle_id`. Once a candidate exists, its
`correlation_id`/`client_order_id` connects the signal, model features, verdict,
duplicate check, order, and later OANDA transaction where that identifier is
available.

Generate a report across all retained log files:

```bash
python -m quantbrain.services.log_report
```

The report summarizes:

- cycle statuses and errors;
- model approval rate and average inference time;
- realized P/L, financing, commissions, and net result from recorded new
  transactions;
- latest balance, NAV, exposure, peak NAV, and drawdown.

## Routine review

During a practice soak test, review at least:

- No repeated `system.failed`, `broker.request.failed`, or
  `performance.capture.failed` events.
- Candle timestamps continue advancing on expected market sessions.
- Spread and price component match the model/dataset assumptions.
- Every candidate has exactly one inference result.
- No client order ID creates more than one order.
- Stops, targets, and units match the intended risk policy.
- Account snapshots reconcile with the OANDA account UI.
- Closed transaction P/L and costs appear in the log report.
- Drawdown remains inside the approved practice limit.

## Debugging sequence

1. Run the report and identify the affected time, error family, cycle ID, or
   client order ID.
2. Search all retained JSONL files for that identifier.
3. Reconstruct the order: market context, candidate, calculated features,
   inference verdict, duplicate lookup, order response, then transaction.
4. Determine whether the cause belongs to broker data, shared rules, model,
   configuration, network/API behavior, or execution.
5. Preserve the relevant log records and configuration names, but never copy
   credentials into an issue or commit.
6. Add a regression test before changing shared rules or broker translation.

Increase `QB_LOG_LEVEL` to `DEBUG` temporarily for request-start events. Return
it to `INFO` after diagnosis to limit noise.

## Failure policy

- Missing credentials or model: startup fails.
- Invalid model registration: startup fails.
- Market-data, quote, inference, or order failure: the cycle fails without
  creating an unapproved replacement order.
- Performance-monitoring failure: logged separately; the trading cycle may
  continue because monitoring must not alter the decision.
- Unknown or duplicate signal: fail closed or skip execution.

Never “fix” a live failure by disabling validation, reusing a MetaTrader model,
deleting deduplication state, or enabling live orders without completing the
practice gates.
