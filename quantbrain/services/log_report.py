"""Summarize QuantBrain JSONL operational and performance logs."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from quantbrain.performance_exclusions import (
    TradeExclusionRegistry,
    transaction_is_excluded,
)


def analyze_records(
    records: Iterable[Mapping[str, Any]],
    exclusions: TradeExclusionRegistry | None = None,
) -> dict[str, Any]:
    exclusions = exclusions or TradeExclusionRegistry()
    event_counts: Counter[str] = Counter()
    cycle_statuses: Counter[str] = Counter()
    error_events: Counter[str] = Counter()
    inference_count = 0
    approved_count = 0
    inference_duration_total = 0.0
    transaction_count = 0
    excluded_transaction_count = 0
    realized_pl = 0.0
    financing = 0.0
    commission = 0.0
    first_timestamp: str | None = None
    last_timestamp: str | None = None
    latest_account: Mapping[str, Any] | None = None

    for record in records:
        event = str(record.get("event", "unknown"))
        timestamp = record.get("timestamp")
        event_counts[event] += 1
        if isinstance(timestamp, str):
            first_timestamp = min(first_timestamp, timestamp) if first_timestamp else timestamp
            last_timestamp = max(last_timestamp, timestamp) if last_timestamp else timestamp
        if record.get("level") == "ERROR":
            error_events[event] += 1
        if event == "trading.cycle.completed":
            cycle_statuses[str(record.get("status", "UNKNOWN"))] += 1
        elif event == "inference.completed":
            inference_count += 1
            approved_count += int(record.get("verdict") is True)
            inference_duration_total += _number(record.get("duration_ms"))
        elif event == "performance.transaction.recorded":
            if transaction_is_excluded(record, exclusions):
                excluded_transaction_count += 1
                continue
            transaction_count += 1
            realized_pl += _number(record.get("realized_pl"))
            financing += _number(record.get("financing"))
            commission += _number(record.get("commission"))
        elif event == "performance.account.snapshot":
            if latest_account is None or str(timestamp or "") >= str(latest_account.get("timestamp", "")):
                latest_account = record

    account_fields = (
        "timestamp",
        "currency",
        "balance",
        "nav",
        "unrealized_pl",
        "cumulative_pl",
        "margin_used",
        "margin_available",
        "open_trade_count",
        "peak_nav",
        "nav_drawdown",
        "nav_drawdown_percent",
    )
    return {
        "period": {"start": first_timestamp, "end": last_timestamp},
        "event_counts": dict(sorted(event_counts.items())),
        "cycle_statuses": dict(sorted(cycle_statuses.items())),
        "inference": {
            "count": inference_count,
            "approved": approved_count,
            "rejected": inference_count - approved_count,
            "approval_rate": approved_count / inference_count if inference_count else None,
            "average_duration_ms": inference_duration_total / inference_count if inference_count else None,
        },
        "transactions": {
            "count": transaction_count,
            "excluded_count": excluded_transaction_count,
            "realized_pl": realized_pl,
            "financing": financing,
            "commission": commission,
            "net_after_costs": realized_pl + financing + commission,
        },
        "latest_account": (
            {field: latest_account.get(field) for field in account_fields}
            if latest_account is not None
            else None
        ),
        "errors": {"count": sum(error_events.values()), "by_event": dict(sorted(error_events.items()))},
    }


def read_log_directory(directory: str | Path) -> tuple[list[Mapping[str, Any]], int]:
    records: list[Mapping[str, Any]] = []
    invalid_lines = 0
    for path in sorted(Path(directory).expanduser().glob("quantbrain.jsonl*")):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                invalid_lines += 1
                continue
            if isinstance(record, Mapping):
                records.append(record)
            else:
                invalid_lines += 1
    return records, invalid_lines


def read_jsonl(path: str | Path) -> tuple[list[Mapping[str, Any]], int]:
    records: list[Mapping[str, Any]] = []
    invalid_lines = 0
    source = Path(path).expanduser()
    if not source.is_file():
        return records, invalid_lines
    for line in source.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            invalid_lines += 1
            continue
        if isinstance(record, Mapping):
            records.append(record)
        else:
            invalid_lines += 1
    return records, invalid_lines


def analyze_forward_ledger(
    records: Iterable[Mapping[str, Any]],
    exclusions: TradeExclusionRegistry | None = None,
) -> dict[str, Any]:
    exclusions = exclusions or TradeExclusionRegistry()
    records = list(records)
    transactions: dict[tuple[str, str], Mapping[str, Any]] = {}
    latest_accounts: dict[str, Mapping[str, Any]] = {}
    account_snapshots: defaultdict[str, list[Mapping[str, Any]]] = defaultdict(list)
    trade_snapshots: defaultdict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for record in records:
        event = record.get("event")
        account_key = str(record.get("account_key") or "unknown")
        if event == "performance.transaction.recorded" and record.get("transaction_id") is not None:
            transactions[(account_key, str(record["transaction_id"]))] = record
        elif event == "performance.account.snapshot":
            account_snapshots[account_key].append(record)
            previous = latest_accounts.get(account_key)
            if previous is None or str(record.get("timestamp", "")) >= str(
                previous.get("timestamp", "")
            ):
                latest_accounts[account_key] = record
        elif event == "performance.trade.snapshot" and record.get("trade_id") is not None:
            trade_snapshots[(account_key, str(record["trade_id"]))].append(record)

    raw_strategy_transactions = [
        item for item in transactions.values() if item.get("strategy_transaction") is True
    ]
    excluded_strategy_transactions = [
        item
        for item in raw_strategy_transactions
        if transaction_is_excluded(item, exclusions)
    ]
    strategy_transactions = [
        item
        for item in raw_strategy_transactions
        if not transaction_is_excluded(item, exclusions)
    ]
    groups: defaultdict[tuple[str, str, int], list[Mapping[str, Any]]] = defaultdict(list)
    for item in strategy_transactions:
        profile = _optional_integer(item.get("profile"))
        instrument = item.get("instrument")
        if profile in {1, 2} and isinstance(instrument, str):
            groups[(str(item.get("account_key") or "unknown"), instrument, profile)].append(item)

    breakdown = []
    for (account_key, instrument, profile), items in sorted(groups.items()):
        resolved = [
            item
            for item in items
            if item.get("trades_closed")
            or item.get("trade_reduced")
            or abs(_number(item.get("net_after_costs"))) > 0
        ]
        resolved.sort(key=lambda item: str(item.get("transaction_time") or item.get("timestamp") or ""))
        pnl = [_number(item.get("net_after_costs")) for item in resolved]
        gains = sum(value for value in pnl if value > 0)
        losses = -sum(value for value in pnl if value < 0)
        largest_winner = max([value for value in pnl if value > 0], default=None)
        holding_hours = []
        for item in resolved:
            opened_at = _parse_timestamp(item.get("entry_time"))
            closed_at = _parse_timestamp(
                item.get("transaction_time") or item.get("timestamp")
            )
            if opened_at is not None and closed_at is not None and closed_at >= opened_at:
                holding_hours.append((closed_at - opened_at).total_seconds() / 3600.0)
        equity = drawdown = peak = 0.0
        maximum_drawdown = 0.0
        for value in pnl:
            equity += value
            peak = max(peak, equity)
            drawdown = peak - equity
            maximum_drawdown = max(maximum_drawdown, drawdown)
        slippage = [
            _number(item.get("slippage_price"))
            for item in items
            if item.get("trade_opened") and item.get("slippage_price") is not None
        ]
        closed_trade_ids = {
            str(closed["trade_id"])
            for item in resolved
            for closed in item.get("trades_closed", [])
            if isinstance(closed, Mapping) and closed.get("trade_id") is not None
        }
        excursions = [
            _number(mark.get("unrealized_pl"))
            for trade_id in closed_trade_ids
            for mark in trade_snapshots.get((account_key, trade_id), [])
            if mark.get("unrealized_pl") is not None
        ]
        breakdown.append(
            {
                "account_key": account_key,
                "instance_id": str(items[0].get("instance_id") or "legacy"),
                "environment": str(items[0].get("environment") or "unknown"),
                "instrument": instrument,
                "profile": profile,
                "transactions": len(items),
                "resolved_trades": len(resolved),
                "wins": sum(value > 0 for value in pnl),
                "win_rate": (sum(value > 0 for value in pnl) / len(pnl)) if pnl else None,
                "gross_profit": gains,
                "gross_loss": losses,
                "profit_factor": (gains / losses) if losses else None,
                "realized_pl": sum(_number(item.get("realized_pl")) for item in resolved),
                "financing": sum(_number(item.get("financing")) for item in resolved),
                "commission": sum(_number(item.get("commission")) for item in resolved),
                "net_after_costs": sum(pnl),
                "maximum_realized_drawdown": maximum_drawdown,
                "largest_winner": largest_winner,
                "net_without_largest_winner": (
                    sum(pnl) - largest_winner if largest_winner is not None else sum(pnl)
                ),
                "average_holding_hours": (
                    sum(holding_hours) / len(holding_hours) if holding_hours else None
                ),
                "maximum_holding_hours": max(holding_hours) if holding_hours else None,
                "average_entry_slippage_price": (
                    sum(slippage) / len(slippage) if slippage else None
                ),
                "observed_max_adverse_unrealized_pl": min(excursions)
                if excursions
                else None,
                "observed_max_favorable_unrealized_pl": max(excursions)
                if excursions
                else None,
                "parameter_hashes": sorted(
                    {
                        str(item["parameter_hash"])
                        for item in items
                        if item.get("parameter_hash")
                    }
                ),
            }
        )

    return {
        "records": len(records),
        "unique_transactions": len(transactions),
        "strategy_transactions": len(strategy_transactions),
        "raw_strategy_transactions": len(raw_strategy_transactions),
        "excluded_strategy_transactions": len(excluded_strategy_transactions),
        "latest_accounts": {
            key: {
                field: value.get(field)
                for field in (
                    "timestamp",
                    "instance_id",
                    "environment",
                    "currency",
                    "balance",
                    "nav",
                    "unrealized_pl",
                    "open_trade_count",
                    "pending_order_count",
                    "peak_nav",
                    "nav_drawdown",
                    "nav_drawdown_percent",
                    "parameter_hash",
                )
            }
            for key, value in sorted(latest_accounts.items())
        },
        "coverage": {
            key: _coverage_summary(items)
            for key, items in sorted(account_snapshots.items())
        },
        "open_trade_marks": sum(len(items) for items in trade_snapshots.values()),
        "by_pair_profile": breakdown,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-dir", default="logs")
    parser.add_argument("--forward-ledger")
    parser.add_argument(
        "--performance-exclusions",
        default="config/performance_trade_exclusions.json",
    )
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args()
    records, invalid_lines = read_log_directory(args.log_dir)
    exclusions = TradeExclusionRegistry.from_file(args.performance_exclusions)
    report = analyze_records(records, exclusions)
    report["records_read"] = len(records)
    report["invalid_lines"] = invalid_lines
    ledger_path = args.forward_ledger or str(
        Path(args.log_dir).expanduser() / "oanda_forward_ledger.jsonl"
    )
    ledger_records, ledger_invalid = read_jsonl(ledger_path)
    report["forward_ledger"] = analyze_forward_ledger(ledger_records, exclusions)
    report["performance_exclusions"] = {
        "path": args.performance_exclusions,
        "active_trade_count": len(exclusions),
    }
    report["forward_ledger"]["path"] = ledger_path
    report["forward_ledger"]["invalid_lines"] = ledger_invalid
    print(json.dumps(report, indent=None if args.compact else 2, sort_keys=True))
    return 0 if records else 1


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _optional_integer(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _coverage_summary(items: list[Mapping[str, Any]]) -> dict[str, Any]:
    timestamps = sorted(
        parsed
        for parsed in (_parse_timestamp(item.get("timestamp")) for item in items)
        if parsed is not None
    )
    gaps = [
        (later - earlier).total_seconds()
        for earlier, later in zip(timestamps, timestamps[1:])
    ]
    return {
        "snapshot_count": len(timestamps),
        "first_snapshot_at": timestamps[0].isoformat() if timestamps else None,
        "last_snapshot_at": timestamps[-1].isoformat() if timestamps else None,
        "maximum_gap_seconds": max(gaps) if gaps else None,
        "maximum_nav_drawdown": max(
            (_number(item.get("nav_drawdown")) for item in items), default=0.0
        ),
        "maximum_nav_drawdown_percent": max(
            (_number(item.get("nav_drawdown_percent")) for item in items),
            default=0.0,
        ),
    }


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        normalized = value.replace("Z", "+00:00")
        if "." in normalized:
            prefix, remainder = normalized.split(".", 1)
            zone_idx = -1
            for delim in ("+", "-"):
                idx = remainder.find(delim)
                if idx != -1:
                    zone_idx = idx
                    break
            if zone_idx != -1:
                fraction = remainder[:zone_idx]
                zone = remainder[zone_idx:]
                normalized = f"{prefix}.{fraction[:6]}{zone}"
            else:
                normalized = f"{prefix}.{remainder[:6]}"
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
