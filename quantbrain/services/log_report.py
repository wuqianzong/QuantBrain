"""Summarize QuantBrain JSONL operational and performance logs."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping


def analyze_records(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    event_counts: Counter[str] = Counter()
    cycle_statuses: Counter[str] = Counter()
    error_events: Counter[str] = Counter()
    inference_count = 0
    approved_count = 0
    inference_duration_total = 0.0
    transaction_count = 0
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-dir", default="logs")
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args()
    records, invalid_lines = read_log_directory(args.log_dir)
    report = analyze_records(records)
    report["records_read"] = len(records)
    report["invalid_lines"] = invalid_lines
    print(json.dumps(report, indent=None if args.compact else 2, sort_keys=True))
    return 0 if records else 1


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


if __name__ == "__main__":
    raise SystemExit(main())
