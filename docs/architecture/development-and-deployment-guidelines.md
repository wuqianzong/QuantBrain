# QuantBrain Development and Deployment Guidelines

## 1. Purpose

QuantBrain is a broker-independent Python decision engine. MetaTrader 5 and any
future trading platform are adapters that provide market data and execute trade
instructions. Broker-specific constraints must not leak into the core decision
logic unless they are explicitly represented in the shared contract.

This document defines the current architecture and safe workflow for future
development, testing, release, and production operation. See the refactor status
ledger for the exact boundary between implemented and planned safeguards.

## 2. Architectural boundary

### Python brain responsibilities

- Validate normalized market snapshots and signal requests.
- Apply shared feature definitions to broker-specific normalized market data.
- Select the strategy and model version.
- Load only the model approved for the request's broker and produce a decision.
- Apply portfolio-level decision and risk policies.
- Return a versioned, broker-neutral response.

### Broker adapter responsibilities

- Collect broker market data and normalize it to the shared schema.
- Submit requests to the Python service.
- Verify response identity, environment, version, and freshness.
- Translate approved trade intents into broker orders.
- Enforce broker-side emergency limits and protective stops.
- Handle connection failures without opening an unapproved trade.
- Prevent duplicate order execution.

Strategy rules should gradually move out of MQL5 and into Python. MQL5 may
continue to generate candidate signals during migration, but new adapters must
not be forced to reimplement an expanding set of strategy rules.

Shared rules do not mean shared observations or models. Each broker owns an
isolated data lineage: broker candles, derived values, training dataset, model,
account state, and execution results. A model trained from MetaTrader data must
not be used for OANDA, and vice versa.

## 3. Repository layout

The QuantBrain repository is the source of truth for all maintained code.

```text
QuantBrain/
├── quantbrain/              # Shared domain, rules, adapters, services and logs
├── production/              # Existing inference and feature extractors
├── bridge/                  # MetaTrader socket service entry points
├── adapters/
│   └── mql5/
│       ├── Experts/ForexEA/ # EA and relative includes
│       └── Include/         # MQL5-wide dependencies
├── research/                # Training, evaluation, and experiments
├── models/                  # Versioned model artifacts and manifests
├── tests/                   # Unit, contract, integration, and regression tests
└── docs/
```

The MetaTrader Wine directory is a deployment target, not a second source of
truth. Routine development must not create two independently edited copies.

## 4. Environment isolation

Development and production must use separate deployment folders, service ports,
accounts, identifiers, logs, and models.

| Property | Development | Production |
|---|---|---|
| Git source | `develop` | Tagged release commit |
| MQL5 folder | `MQL5/Experts/QuantBrain_Dev` | `MQL5/Experts/QuantBrain_Prod` |
| Python port | `5555` | `5556` |
| Trading account | Demo/test | Live |
| Magic numbers | Development range | Production range |
| Models | Experimental/approved test models | Release-approved models only |
| Logs | Development logs | Production audit logs |

OANDA practice and live accounts must also use separate credentials, model
artifacts, logs, performance-state files, and explicit environment settings.

Separate MetaTrader terminal instances or Wine prefixes provide stronger
isolation and are preferred for live trading. Separate folders and ports are the
minimum acceptable boundary.

Production must never infer its environment solely from the port or filename.
Both sides must explicitly identify and validate the environment.

## 5. Python–adapter contract

The protocol is a versioned public interface. Changes to it require contract
tests and coordinated adapter updates.

Every request should contain at least:

```json
{
  "header": {
    "request_id": "unique-signal-id",
    "environment": "development",
    "protocol_version": "1.0",
    "strategy_id": "prod_brain_trend_002",
    "symbol": "EURUSD",
    "timestamp": "2026-09-05T10:00:00Z"
  },
  "payload": {}
}
```

Every response should contain at least:

```json
{
  "status": "OK",
  "request_id": "unique-signal-id",
  "environment": "development",
  "protocol_version": "1.0",
  "strategy_id": "prod_brain_trend_002",
  "model_version": "profile5-phase2-v1",
  "result": {
    "probability": 0.72,
    "threshold": 0.50,
    "verdict": true
  },
  "error": null
}
```

The adapter must reject responses with an unexpected request ID, environment,
protocol version, strategy, model, symbol, or timestamp. Requests must use an
explicit framing rule, such as a length prefix, rather than assuming one TCP
read contains a complete JSON document.

## 6. MQL5 deployment workflow

MetaTrader running through Wine compiles and executes files from its virtual
Windows `MQL5` directories. It is not expected to execute source directly from
the QuantBrain repository.

```text
QuantBrain/adapters/mql5
        │ edit, review, and version
        ▼
one-way deployment command
        ▼
Wine MetaTrader/MQL5
        │ compile and test
        ▼
MetaTrader Strategy Tester or terminal
```

Deployment must be dry-run-first and must require an explicit `--apply` action.
It should copy only maintained source and required headers. It must not copy or
track nested `.git` directories, `.DS_Store`, compiled `.ex5` files, DLL copies,
logs, reports, tester caches, credentials, or local MetaEditor settings.

The default deployment target is development. Production deployment must
require an explicit environment selection and a tagged release. It should also
record the deployed Git commit and model manifest.

If an emergency edit is made in MetaEditor, import it deliberately, inspect the
diff, test it, and commit it back to QuantBrain immediately. Do not establish a
routine bidirectional synchronization process.

## 7. Test gates

Changes should progress through these gates in order.

### Gate 1: Static and unit tests

- Python imports and configuration load successfully.
- Every configured model loads or startup fails visibly.
- Feature calculations pass deterministic unit tests.
- Request and response schemas reject invalid values.
- MQL5 source compiles with zero errors; warnings are reviewed.

### Gate 2: Contract smoke test

- A saved request is accepted by Python.
- Required model features are present and ordered correctly.
- The response contains matching identity and version fields.
- Malformed, incomplete, stale, and unknown-strategy requests fail closed.

### Gate 3A: Python–MQL5 integration test

- Use the development port and a demo account.
- Confirm exactly one complete request and response per signal.
- Verify accepted and rejected decisions on both sides.
- Verify duplicate requests cannot create duplicate orders.
- Verify Python shutdown, timeout, and reconnect behavior.

### Gate 3B: Python–OANDA integration test

- Use an OANDA practice account and an OANDA-specific model.
- Start with order submission disabled and inspect dry-run decisions.
- Verify candle component, timestamps, instrument, units, stops, and targets.
- Enable practice orders only after reviewing dry-run logs.
- Reconcile orders, fills, account snapshots, costs, and transaction records
  against the OANDA UI.

### Gate 4: Strategy regression test

Compare the prior release and candidate using the same broker dataset, symbol,
dates, price component, spread, commission, deposit, and input parameters. A
pure refactor must reproduce that broker's features and decisions unless a
reviewed change explicitly states otherwise. Do not compare MetaTrader and
OANDA numeric indicators as an equality test.

### Gate 5: Demo soak test

Run continuously on a demo account and review latency, disconnects, malformed
messages, rejected signals, model identity, order duplication, and risk limits.

### Gate 6: Production release

Production requires a reviewed release commit, a Git tag, approved model
artifacts, completed regression evidence, and an explicit deployment action.

## 8. Failure and risk policy

- Failure to contact or validate the Python brain means no new trade.
- A partially loaded strategy registry must prevent service startup from becoming
  ready.
- Protective stops and emergency account limits remain enforceable in the
  broker adapter when Python is unavailable.
- Replayed or duplicate request IDs must be idempotent.
- Logs must identify environment, Git commit, strategy, model version, request
  ID, decision, latency, and failure reason.
- Long-running broker services must retain account/equity snapshots and
  incremental trade outcomes so performance and drawdown can be reconstructed.
- Credentials and account configuration must never be committed.

Historical backtests should support an offline replay mode for recorded model
decisions. Depending on a live socket during every Strategy Tester run can make
results slow or non-reproducible.

## 9. Branch and release policy

- Perform normal work on `develop` or short-lived branches from `develop`.
- Keep commits focused and reviewable.
- Preserve model behavior while refactoring by adding characterization tests
  before changing feature logic.
- Merge into the release branch only after all applicable test gates pass.
- Tag every production release and retain its model manifest and evaluation
  evidence.
- Never deploy an arbitrary working tree or experimental model to production.

## 10. Migration priorities

Completed foundations include deterministic Python packaging, shared domain and
broker contracts, the direct OANDA adapter, active Profile 5 Python rules,
practice/live order gates, structured logging, performance tracking, log
reporting, focused tests, and the first reproducible OANDA data/label/training
pipeline. The first OANDA model candidate failed chronological validation and
was not promoted.

The next priorities are:

1. Diagnose and improve OANDA Profile 5 discrimination without relaxing the
   chronological quality gate.
2. Add runtime model-manifest verification and build metadata.
3. Add OANDA sizing and portfolio risk controls.
4. Complete sustained practice soak testing after a model passes validation.
5. Establish versioned request and response schemas.
6. Add a dry-run-first MQL5 development deployment command.
7. Compile and characterize the copied MQL5 adapter without changing behavior.
8. Gradually port selected broker-independent rules from retained MQL5 strategies.

Correctness and reproducibility take priority over reorganizing code for style.
Each migration step must leave a recoverable commit and preserve the previous
working release.
