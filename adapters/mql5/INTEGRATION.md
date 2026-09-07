# MQL5 Adapter

This directory contains the MetaTrader 5 adapter for QuantBrain. The Python
service provides shared rules and inference infrastructure; this adapter
collects MetaTrader market context, calls the MetaTrader-specific model, and
executes MT5 orders. MetaTrader data and models are not shared with OANDA.

The currently exercised route focuses on the QuantBrain-assisted Profile 5.
Other retained strategy files are historical or inactive unless the compiled EA
configuration explicitly enables them.

## Deployment layout

Copy the repository paths into the matching MetaTrader data-directory paths:

- `Experts/ForexEA/` to `MQL5/Experts/ForexEA/`
- `Include/NativeSocket.mqh` to `MQL5/Include/NativeSocket.mqh`

`AIOracleService.mqh` uses `NativeSocket.mqh`, which imports the Windows system
library `ws2_32.dll`. MetaTrader must permit DLL imports for native TCP calls.

The source files are preserved in their original encodings to avoid changing
compiler behavior during migration. Compiled programs, DLL copies, terminal
logs, reports, and local MetaEditor settings are intentionally excluded.

Until the copied adapter has been compiled and integration-tested, retain the
original ForexEA working directory as the recovery source.

For the repository-wide architecture and current migration status, see
`docs/architecture/broker-adapters.md` and `docs/refactor-status.md` at the
repository root.
