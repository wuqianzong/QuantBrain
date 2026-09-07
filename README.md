# QuantBrain

QuantBrain is a quantitative trading system in which Python owns reusable
strategy rules and model inference, while each broker keeps its own market data,
derived values, trained models, account state, and execution adapter.

The repository currently supports two broker paths:

```text
MetaTrader 5
MQL5 data and active Profile 5 candidate -> Python QuantBrain inference
                                        -> MQL5 order execution

OANDA
OANDA candles -> shared Python rules applied to OANDA data
              -> OANDA-trained model -> OANDA REST execution
```

The governing rule is strict broker data lineage:

```text
MetaTrader data -> MetaTrader features -> MetaTrader model -> MetaTrader orders
OANDA data      -> OANDA features      -> OANDA model      -> OANDA orders
```

Rules and software components may be shared. Broker observations, calculated
feature values, datasets, model artifacts, and execution results must not be
mixed.

## Current status

| Area | Status |
|---|---|
| Existing MetaTrader/MQL5 route | Preserved; MQL5 remains deployable in its Wine environment |
| Shared Python domain and broker contracts | Implemented |
| Profile 5 rules in Python | H1 execution scaffold and orderless H3 collector implemented; no P5 variant is approved for OANDA orders |
| Rule-based Profile 1/2 and shared exits | Broker-neutral Python port, OANDA practice runtime, and historical replay implemented |
| Local strategy console | Practice-only account display, P1/P2 entry controls, parameters, H3 shadow controls, and audit trail implemented |
| OANDA candles, quotes, account and order API | Implemented |
| OANDA SGD risk sizing | Implemented and verified read-only for EUR/USD and USD/JPY; not connected to an enabled order path |
| OANDA model | First OANDA-only research candidate trained; failed validation and is not active |
| OANDA Profile 5 H3 | Historically rejected after failed major-pair replication and untouched pre-2015 holdout; collector is orderless research observation only |
| OANDA Profile 7 | New research namespace implemented; trend, momentum, and fixing-reversal candidates all rejected in development; no order path and untouched cross-pair panels preserved |
| OANDA order submission | Disabled by default; practice-first safety gate |
| Structured diagnostics and performance logs | Implemented |
| Automated tests | Implemented for contracts, rules, adapter safety, logging, and performance tracking |
| Live-trading approval | Not granted; practice validation remains required |

The older MQL5 strategies are retained as reference material. They have not
been deleted, silently enabled, or automatically ported.

## Repository map

```text
quantbrain/             Shared runtime, rules, indicators, broker interfaces,
                        observability, performance tracking, and services
production/             Existing model inference and feature extractors
bridge/                 Existing MetaTrader-to-Python socket services
adapters/mql5/           Version-controlled MQL5 source
models/                 Existing model artifacts
research/               Experiments and training work
tests/                  Automated Python tests
docs/                   Architecture, operations, status, and historical specs
```

## Development setup

Use the repository's QuantBrain Python environment, then install the project:

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

For OANDA, copy `.env.example` to `.env`, provide practice credentials and the
path to an OANDA-trained model, and keep order submission disabled initially:

```bash
set -a
source .env
set +a
python -m quantbrain.services.oanda_trader --once
```

Continuous quiet operation writes JSONL logs without console output:

```bash
python -m quantbrain.services.oanda_trader --no-console
```

Summarize operational health and trading performance with:

```bash
python -m quantbrain.services.log_report
```

Start the local OANDA practice console with:

```bash
python -m quantbrain.services.control_console
```

Then open `http://127.0.0.1:8765`. The console refuses live OANDA
environments. Its Profile 1/2 switches block new entries and cancel matching
pending entries, but intentionally leave exit protection running for existing
positions. Its separately audited **Allow practice orders** switch controls
whether approved entries may reach the displayed mock account.

On macOS, [Start QuantBrain Console.command](Start%20QuantBrain%20Console.command)
provides the same workflow: double-click it in Finder, keep its Terminal window
open, and use the browser page it opens. Do not open
`quantbrain/console_static/index.html` directly; a `file://` page has no
backend connection or control token.

## Safety

- Practice is the default OANDA environment.
- `QB_ENABLE_ORDER_SUBMISSION=false` is the default.
- Live order submission requires a second explicit confirmation variable.
- A missing or invalid OANDA-specific model prevents startup.
- Duplicate client order IDs are checked before submission.
- Credentials and account IDs are excluded or redacted from logs.
- The browser console receives no OANDA credential and displays only a masked
  account identifier.
- Monitoring failures are logged but do not change trading decisions.

This software can lose money. Historical results do not establish future
performance, and passing tests does not constitute approval for live trading.

Start with the [documentation index](docs/README.md) and the
[current refactor status](docs/refactor-status.md). The
[strategy catalog](docs/strategy-catalog.md) records which variants are active,
research-only, superseded, or retained for reference. The
[Python-enabled OANDA pipeline guide](docs/architecture/python-oanda-strategy-pipeline.md)
documents the complete P1/P2/P5 runtime, console, automatic exits, state and
logs for future maintainers.
