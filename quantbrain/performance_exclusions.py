"""Auditable exclusions from strategy-performance and drift calculations.

The broker ledger remains append-only.  This module only classifies known trades
when producing analysis, reports, and warnings.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class TradeExclusion:
    account_key: str
    trade_id: str
    classification: str
    reason: str
    evidence: str | None = None

    def public_fields(self) -> dict[str, Any]:
        return {
            "excluded_from_performance": True,
            "exclusion_classification": self.classification,
            "exclusion_reason": self.reason,
            "exclusion_evidence": self.evidence,
        }


class TradeExclusionRegistry:
    def __init__(self, exclusions: Iterable[TradeExclusion] = ()) -> None:
        self._by_key = {
            (item.account_key, item.trade_id): item for item in exclusions
        }

    @classmethod
    def from_file(cls, path: str | Path | None) -> "TradeExclusionRegistry":
        if path is None:
            return cls()
        source = Path(path).expanduser()
        if not source.is_file():
            return cls()
        payload = json.loads(source.read_text(encoding="utf-8"))
        if payload.get("schema_version") != 1:
            raise ValueError("performance exclusion schema_version must be 1")
        exclusions = []
        for raw in payload.get("exclusions", []):
            if not isinstance(raw, Mapping) or raw.get("active", True) is not True:
                continue
            account_key = str(raw.get("account_key") or "").strip()
            trade_id = str(raw.get("trade_id") or "").strip()
            reason = str(raw.get("reason") or "").strip()
            classification = str(raw.get("classification") or "").strip()
            if not account_key or not trade_id or not reason or not classification:
                raise ValueError(
                    "active performance exclusions require account_key, trade_id, "
                    "classification, and reason"
                )
            exclusions.append(
                TradeExclusion(
                    account_key=account_key,
                    trade_id=trade_id,
                    classification=classification,
                    reason=reason,
                    evidence=(str(raw["evidence"]) if raw.get("evidence") else None),
                )
            )
        return cls(exclusions)

    def get(self, account_key: Any, trade_id: Any) -> TradeExclusion | None:
        return self._by_key.get((str(account_key), str(trade_id)))

    def excluded_trade_ids(self, account_key: Any) -> set[str]:
        key = str(account_key)
        return {trade_id for (account, trade_id) in self._by_key if account == key}

    def __len__(self) -> int:
        return len(self._by_key)


def closed_trade_ids(record: Mapping[str, Any]) -> set[str]:
    """Return the broker trade IDs resolved by a transaction ledger record."""

    result = set()
    for closed in record.get("trades_closed") or []:
        if isinstance(closed, Mapping) and closed.get("trade_id") is not None:
            result.add(str(closed["trade_id"]))
    reduced = record.get("trade_reduced")
    if isinstance(reduced, Mapping) and reduced.get("trade_id") is not None:
        result.add(str(reduced["trade_id"]))
    return result


def transaction_is_excluded(
    record: Mapping[str, Any], registry: TradeExclusionRegistry
) -> bool:
    """Identify ledger records attributable entirely to an excluded trade."""

    account_key = record.get("account_key") or "unknown"
    opened = record.get("trade_opened")
    if isinstance(opened, Mapping) and opened.get("trade_id") is not None:
        return registry.get(account_key, opened["trade_id"]) is not None

    trade_ids = closed_trade_ids(record)
    if not trade_ids:
        return False
    return all(registry.get(account_key, trade_id) is not None for trade_id in trade_ids)
