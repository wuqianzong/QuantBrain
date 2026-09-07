"""Summarize the persistent OANDA H3 shadow ledger and forward release gates."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

from quantbrain.domain import OrderSide
from quantbrain.services.oanda_h3_shadow import ShadowStateStore, _utc_iso
from quantbrain.strategies.profile5_h3_exit import (
    H3RunnerState,
    H3_RUNNER_STOP_ATR,
    evaluate_completed_m15,
)


DEFAULT_STATE = Path("logs/oanda_h3_shadow_state.json")
DEFAULT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/shadow_forward_report.json"
)
HISTORICAL_HOLDOUT_REPORT = Path(
    "artifacts/oanda_profile5_h3/reports/pre2015_holdout.json"
)
ROLLOVER_TIMEZONE = "America/New_York"
SLIPPAGE_PIPS_PER_SIDE = 0.10
MINIMUM_SHADOW_DAYS = 365.25 / 2.0
MINIMUM_RESOLVED_TRADES = 75
SHADOW_STOP_RISK_PERCENT = 0.25
MAXIMUM_SHADOW_DRAWDOWN_PERCENT = 12.0


def _coverage_status(
    state: Mapping[str, Any], now: pd.Timestamp
) -> dict[str, Any]:
    monitor = state.get("monitor")
    if not isinstance(monitor, Mapping):
        return {
            "valid": False,
            "fresh": False,
            "continuous_since": None,
            "last_success_at": None,
            "continuous_days": 0.0,
            "staleness_seconds": None,
            "maximum_allowed_gap_seconds": None,
            "cycle_count": 0,
            "interruption_count": 0,
        }
    continuous_since = monitor.get("continuous_since")
    last_success_at = monitor.get("last_success_at")
    allowed = monitor.get("maximum_allowed_gap_seconds")
    valid = bool(continuous_since and last_success_at and allowed)
    if not valid:
        continuous_days = 0.0
        staleness_seconds = None
        fresh = False
    else:
        continuous = pd.Timestamp(str(continuous_since))
        last = pd.Timestamp(str(last_success_at))
        continuous_days = max(0.0, (last - continuous).total_seconds() / 86400.0)
        staleness_seconds = max(0.0, (now - last).total_seconds())
        fresh = staleness_seconds <= float(allowed)
    return {
        "valid": valid,
        "fresh": fresh,
        "continuous_since": continuous_since,
        "last_success_at": last_success_at,
        "continuous_days": continuous_days,
        "staleness_seconds": staleness_seconds,
        "maximum_allowed_gap_seconds": allowed,
        "cycle_count": int(monitor.get("cycle_count", 0)),
        "interruption_count": len(monitor.get("coverage_interruptions", [])),
    }


def _opened_in_window(
    records: Sequence[Mapping[str, Any]], continuous_since: str | None
) -> list[Mapping[str, Any]]:
    if not continuous_since:
        return []
    start = pd.Timestamp(continuous_since)
    return [
        item
        for item in records
        if item.get("opened_at")
        and pd.Timestamp(str(item["opened_at"])) >= start
    ]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _historical_research_gate(path: Path = HISTORICAL_HOLDOUT_REPORT) -> dict[str, Any]:
    if not path.exists():
        return {
            "passed": False,
            "status": "MISSING",
            "path": str(path),
            "sha256": None,
            "reason": "PREREGISTERED_HISTORICAL_HOLDOUT_MISSING",
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "passed": False,
            "status": "INVALID",
            "path": str(path),
            "sha256": _sha256(path),
            "reason": "PREREGISTERED_HISTORICAL_HOLDOUT_INVALID",
        }
    status = str(payload.get("status", "UNKNOWN"))
    checks = payload.get("success_checks")
    passed = bool(
        status == "PASSED"
        and isinstance(checks, Mapping)
        and checks
        and all(bool(value) for value in checks.values())
    )
    return {
        "passed": passed,
        "status": status,
        "path": str(path),
        "sha256": _sha256(path),
        "reason": None if passed else "PREREGISTERED_HISTORICAL_HOLDOUT_FAILED",
    }


def _verify_state_audit(state_path: Path) -> dict[str, Any]:
    audit_path = state_path.with_suffix(".audit.jsonl")
    if not audit_path.exists():
        return {
            "passed": False,
            "records": 0,
            "state_matches_head": False,
            "issues": ["AUDIT_JOURNAL_MISSING"],
            "path": str(audit_path),
        }
    previous_hash = None
    records = 0
    head_state_hash = None
    first_observed_at = None
    issues = []
    try:
        with audit_path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                record = json.loads(line)
                records += 1
                if first_observed_at is None:
                    first_observed_at = str(record["observed_at"])
                core = {
                    "schema_version": record["schema_version"],
                    "sequence": record["sequence"],
                    "observed_at": record["observed_at"],
                    "state_sha256": record["state_sha256"],
                    "previous_record_sha256": record["previous_record_sha256"],
                }
                expected_hash = ShadowStateStore._record_digest(core)
                if int(record["sequence"]) != records:
                    issues.append(f"SEQUENCE_MISMATCH_LINE_{line_number}")
                if record["previous_record_sha256"] != previous_hash:
                    issues.append(f"CHAIN_MISMATCH_LINE_{line_number}")
                if record["record_sha256"] != expected_hash:
                    issues.append(f"RECORD_HASH_MISMATCH_LINE_{line_number}")
                previous_hash = str(record["record_sha256"])
                head_state_hash = str(record["state_sha256"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        issues.append(f"AUDIT_PARSE_ERROR_{type(exc).__name__}")
    current_state_hash = _sha256(state_path)
    state_matches = bool(head_state_hash and head_state_hash == current_state_hash)
    if not state_matches:
        issues.append("STATE_DOES_NOT_MATCH_AUDIT_HEAD")
    return {
        "passed": bool(records and not issues),
        "records": records,
        "state_matches_head": state_matches,
        "head_record_sha256": previous_hash,
        "first_observed_at": first_observed_at,
        "issues": issues,
        "path": str(audit_path),
    }


def _align_coverage_to_audit(
    coverage: Mapping[str, Any], ledger_audit: Mapping[str, Any]
) -> dict[str, Any]:
    result = dict(coverage)
    result["adjusted_to_audit_start"] = False
    first_audit = ledger_audit.get("first_observed_at")
    continuous_since = result.get("continuous_since")
    last_success = result.get("last_success_at")
    if not (ledger_audit.get("passed") and first_audit and continuous_since and last_success):
        return result
    effective_start = max(pd.Timestamp(continuous_since), pd.Timestamp(str(first_audit)))
    if effective_start > pd.Timestamp(continuous_since):
        result["continuous_since"] = _utc_iso(effective_start)
        result["continuous_days"] = max(
            0.0,
            (pd.Timestamp(last_success) - effective_start).total_seconds() / 86400.0,
        )
        result["adjusted_to_audit_start"] = True
    return result


def _snapshot_for_time(
    snapshots: Sequence[Mapping[str, Any]], timestamp: pd.Timestamp
) -> Mapping[str, Any] | None:
    available = [
        item
        for item in snapshots
        if pd.Timestamp(str(item["observed_at"])) <= timestamp
    ]
    return available[-1] if available else None


def _financing_adjustment(
    trade: Mapping[str, Any], snapshots: Sequence[Mapping[str, Any]]
) -> tuple[float, list[dict[str, Any]], bool]:
    opened = pd.Timestamp(str(trade["opened_at"])).tz_convert(ROLLOVER_TIMEZONE)
    closed = pd.Timestamp(str(trade["closed_at"])).tz_convert(ROLLOVER_TIMEZONE)
    instrument = str(trade["instrument"])
    side = str(trade["side"])
    adjustment = 0.0
    charges = []
    complete = True
    for date in pd.date_range(opened.date(), closed.date(), freq="D", inclusive="both"):
        rollover = pd.Timestamp(
            year=date.year,
            month=date.month,
            day=date.day,
            hour=17,
            tz=ROLLOVER_TIMEZONE,
        )
        if not opened < rollover < closed:
            continue
        snapshot = _snapshot_for_time(snapshots, rollover.tz_convert("UTC"))
        metadata = (
            snapshot.get("instruments", {}).get(instrument)
            if snapshot is not None
            else None
        )
        if not isinstance(metadata, dict):
            complete = False
            continue
        schedule = {
            str(item["dayOfWeek"]): int(item["daysCharged"])
            for item in metadata.get("financing_days_of_week", [])
        }
        days = schedule.get(rollover.day_name().upper())
        if days is None:
            complete = False
            continue
        rate = float(metadata["long_rate"] if side == "BUY" else metadata["short_rate"])
        price_adjustment = rate * float(trade["entry_price"]) * days / 365.0
        adjustment += price_adjustment
        charges.append(
            {
                "rollover_time": _utc_iso(rollover),
                "days_charged": days,
                "annual_rate": rate,
                "price_adjustment": price_adjustment,
                "snapshot_observed_at": snapshot["observed_at"],
            }
        )
    return adjustment, charges, complete


def cost_trade(
    trade: Mapping[str, Any], snapshots: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    financing_price, charges, complete = _financing_adjustment(trade, snapshots)
    entry_snapshot = _snapshot_for_time(
        snapshots, pd.Timestamp(str(trade["opened_at"]))
    )
    metadata = (
        entry_snapshot.get("instruments", {}).get(str(trade["instrument"]))
        if entry_snapshot is not None
        else None
    )
    if not isinstance(metadata, dict):
        pip_size = None
        complete = False
        slippage_price = 0.0
    else:
        pip_size = 10.0 ** int(metadata["pip_location"])
        slippage_price = 2.0 * SLIPPAGE_PIPS_PER_SIDE * pip_size
    net_atr = float(trade["pnl_atr_gross"]) + (
        (financing_price - slippage_price) / float(trade["entry_atr"])
    )
    return {
        **dict(trade),
        "estimated_financing_price": financing_price,
        "modeled_slippage_price": slippage_price,
        "pnl_atr_after_estimated_costs": net_atr,
        "cost_metadata_complete": complete,
        "financing_charges": charges,
    }


def _metrics(trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {
            "trades": 0,
            "profit_factor": None,
            "net_atr": 0.0,
            "mean_atr": None,
            "maximum_drawdown_atr": 0.0,
            "cost_metadata_complete": True,
        }
    ordered = sorted(trades, key=lambda item: str(item["closed_at"]))
    pnl = [float(item["pnl_atr_after_estimated_costs"]) for item in ordered]
    gains = sum(value for value in pnl if value > 0)
    losses = -sum(value for value in pnl if value < 0)
    equity = 0.0
    peak = 0.0
    drawdown = 0.0
    for value in pnl:
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {
        "trades": len(pnl),
        "profit_factor": gains / losses if losses else None,
        "net_atr": sum(pnl),
        "mean_atr": sum(pnl) / len(pnl),
        "maximum_drawdown_atr": drawdown,
        "cost_metadata_complete": all(
            bool(item["cost_metadata_complete"]) for item in ordered
        ),
    }


def _checkpoint_parity(checkpoints: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    required = {
        "side",
        "entry_price",
        "entry_atr",
        "executable_close",
        "previous_highest_checkpoint",
        "raw_rsi_window",
        "checkpoint_atr",
        "directional_rsi_mean",
        "directional_rsi_upper_bound",
        "action",
    }
    matched = 0
    incomplete = 0
    mismatches = []
    for index, checkpoint in enumerate(checkpoints):
        if not required.issubset(checkpoint):
            incomplete += 1
            continue
        try:
            decision = evaluate_completed_m15(
                H3RunnerState(
                    side=OrderSide(str(checkpoint["side"])),
                    entry_price=float(checkpoint["entry_price"]),
                    entry_atr=float(checkpoint["entry_atr"]),
                    highest_checkpoint=int(checkpoint["previous_highest_checkpoint"]),
                ),
                float(checkpoint["executable_close"]),
                [float(value) for value in checkpoint["raw_rsi_window"]],
            )
            fields_match = (
                decision.action.value == checkpoint["action"]
                and abs(float(decision.checkpoint_atr) - float(checkpoint["checkpoint_atr"]))
                <= 1e-10
                and abs(
                    float(decision.directional_rsi_mean)
                    - float(checkpoint["directional_rsi_mean"])
                )
                <= 1e-10
                and abs(
                    float(decision.rsi_upper_bound)
                    - float(checkpoint["directional_rsi_upper_bound"])
                )
                <= 1e-10
            )
        except (TypeError, ValueError):
            fields_match = False
        if fields_match:
            matched += 1
        else:
            mismatches.append(index)
    observations = len(checkpoints)
    return {
        "observations": observations,
        "matched": matched,
        "incomplete": incomplete,
        "mismatch_indices": mismatches,
        "agreement": matched / observations if observations else None,
        "passed": observations > 0 and matched == observations,
    }


def _mark_to_market(
    state: Mapping[str, Any],
    snapshots: Sequence[Mapping[str, Any]],
    costed_closed: Sequence[Mapping[str, Any]],
    continuous_since: str | None = None,
) -> dict[str, Any]:
    points = []
    metadata_complete = True
    for mark in state.get("portfolio_marks", []):
        mark_time = pd.Timestamp(str(mark["observed_at"]))
        if continuous_since and mark_time < pd.Timestamp(continuous_since):
            continue
        marked_trades = [
            item
            for item in costed_closed
            if pd.Timestamp(str(item["closed_at"])) <= mark_time
        ]
        for instrument, position in mark.get("instruments", {}).items():
            if not isinstance(position, Mapping):
                continue
            if continuous_since and pd.Timestamp(str(position["opened_at"])) < pd.Timestamp(
                continuous_since
            ):
                continue
            pseudo_trade = {
                "instrument": instrument,
                "side": position["side"],
                "opened_at": position["opened_at"],
                "closed_at": mark["observed_at"],
                "entry_price": position["entry_price"],
                "entry_atr": position["entry_atr"],
                "pnl_atr_gross": position["pnl_atr_gross"],
            }
            marked_trades.append(cost_trade(pseudo_trade, snapshots))
        complete = all(
            bool(item.get("cost_metadata_complete")) for item in marked_trades
        )
        metadata_complete = metadata_complete and complete
        total_atr = sum(
            float(item["pnl_atr_after_estimated_costs"]) for item in marked_trades
        )
        points.append(
            {
                "observed_at": mark["observed_at"],
                "equity_percent": total_atr
                * SHADOW_STOP_RISK_PERCENT
                / H3_RUNNER_STOP_ATR,
                "cost_metadata_complete": complete,
            }
        )
    peak = 0.0
    maximum_drawdown = 0.0
    for point in points:
        equity = float(point["equity_percent"])
        peak = max(peak, equity)
        maximum_drawdown = max(maximum_drawdown, peak - equity)
    passed = bool(
        points
        and metadata_complete
        and maximum_drawdown <= MAXIMUM_SHADOW_DRAWDOWN_PERCENT
    )
    return {
        "observations": len(points),
        "stop_risk_percent_per_instrument": SHADOW_STOP_RISK_PERCENT,
        "maximum_drawdown_percent": maximum_drawdown if points else None,
        "maximum_allowed_drawdown_percent": MAXIMUM_SHADOW_DRAWDOWN_PERCENT,
        "cost_metadata_complete": metadata_complete,
        "passed": passed,
        "points": points,
    }


def _state_integrity(
    state: Mapping[str, Any], continuous_since: str | None
) -> dict[str, Any]:
    issues = []
    instruments = state.get("instruments", {})
    if set(instruments) != {"EUR_USD", "USD_JPY"}:
        issues.append("FROZEN_INSTRUMENT_SET_MISMATCH")
    trade_keys = []
    for trade in state.get("closed_trades", []):
        trade_keys.append((trade.get("instrument"), trade.get("signal_time"), trade.get("side")))
    for instrument, instrument_state in instruments.items():
        position = instrument_state.get("position")
        if not isinstance(position, Mapping):
            continue
        trade_keys.append((instrument, position.get("signal_time"), position.get("side")))
        if continuous_since and pd.Timestamp(str(position.get("opened_at"))) < pd.Timestamp(
            continuous_since
        ):
            issues.append(f"{instrument}_POSITION_SPANS_COVERAGE_RESET")
        try:
            direction = 1.0 if position["side"] == "BUY" else -1.0
            expected_stop = float(position["entry_price"]) - (
                direction * H3_RUNNER_STOP_ATR * float(position["entry_atr"])
            )
            if abs(expected_stop - float(position["stop_loss"])) > 1e-10:
                issues.append(f"{instrument}_STOP_MISMATCH")
            if not instrument_state.get("last_processed_m15"):
                issues.append(f"{instrument}_MISSING_POSITION_CURSOR")
        except (KeyError, TypeError, ValueError):
            issues.append(f"{instrument}_INVALID_POSITION")
    if len(trade_keys) != len(set(trade_keys)):
        issues.append("DUPLICATE_ENTRY")
    if continuous_since:
        start = pd.Timestamp(continuous_since)
        stale = [
            item
            for item in state.get("skipped_signals", [])
            if item.get("reason") == "STALE_OR_EARLY_SIGNAL"
            and pd.Timestamp(str(item["decision_time"])) >= start
        ]
        if stale:
            issues.append("STALE_SIGNAL_DURING_CONTINUOUS_WINDOW")
    return {"passed": not issues, "issues": issues}


def analyze(state_path: Path, report_path: Path) -> dict[str, Any]:
    state = ShadowStateStore(state_path).load()
    snapshots = state.get("financing_snapshots", [])
    now = pd.Timestamp(datetime.now(timezone.utc))
    coverage = _coverage_status(state, now)
    ledger_audit = _verify_state_audit(state_path)
    coverage = _align_coverage_to_audit(coverage, ledger_audit)
    elapsed_days = coverage["continuous_days"]
    continuous_since = coverage["continuous_since"]
    all_closed = state.get("closed_trades", [])
    window_closed = _opened_in_window(all_closed, continuous_since)
    costed = [cost_trade(item, snapshots) for item in window_closed]
    all_checkpoints = state.get("checkpoints", [])
    window_checkpoints = _opened_in_window(all_checkpoints, continuous_since)
    window_skipped = (
        [
            item
            for item in state.get("skipped_signals", [])
            if item.get("decision_time")
            and pd.Timestamp(str(item["decision_time"])) >= pd.Timestamp(continuous_since)
        ]
        if continuous_since
        else []
    )
    metrics = _metrics(costed)
    checkpoint_parity = _checkpoint_parity(window_checkpoints)
    mark_to_market = _mark_to_market(state, snapshots, costed, continuous_since)
    integrity = _state_integrity(state, continuous_since)
    research_gate = _historical_research_gate()
    active = {
        instrument: payload.get("position")
        for instrument, payload in state["instruments"].items()
        if payload.get("position") is not None
    }
    pf_pass = (
        metrics["profit_factor"] is not None and metrics["profit_factor"] >= 1.05
    )
    unresolved_errors = [
        item
        for item in state.get("operational_errors", [])
        if item.get("resolved_at") is None
    ]
    report = {
        "schema_version": 1,
        "created_at": _utc_iso(now),
        "classification": (
            "SHADOW_IN_PROGRESS"
            if research_gate["passed"]
            else "RESEARCH_REJECTED_SHADOW_OBSERVATION_ONLY"
        ),
        "ledger": {
            "path": str(state_path),
            "sha256": _sha256(state_path),
            "forward_start": coverage["continuous_since"],
            "last_updated": state["updated_at"],
            "continuous_elapsed_days": elapsed_days,
            "coverage": coverage,
        },
        "portfolio": metrics,
        "mark_to_market": mark_to_market,
        "checkpoint_parity": checkpoint_parity,
        "state_integrity": integrity,
        "ledger_audit": ledger_audit,
        "historical_research_gate": research_gate,
        "by_instrument": {
            instrument: _metrics(
                [item for item in costed if item["instrument"] == instrument]
            )
            for instrument in state["instruments"]
        },
        "active_positions": active,
        "audit_counts": {
            "closed_trades": len(costed),
            "checkpoints": len(window_checkpoints),
            "skipped_signals": len(window_skipped),
            "financing_snapshots": len(snapshots),
            "operational_errors": len(state.get("operational_errors", [])),
            "unresolved_operational_errors": len(unresolved_errors),
            "lifetime_closed_trades": len(all_closed),
            "lifetime_checkpoints": len(all_checkpoints),
            "lifetime_skipped_signals": len(state.get("skipped_signals", [])),
        },
        "shadow_gate": {
            "minimum_calendar_days": MINIMUM_SHADOW_DAYS,
            "minimum_resolved_trades": MINIMUM_RESOLVED_TRADES,
            "time_progress": min(1.0, elapsed_days / MINIMUM_SHADOW_DAYS),
            "trade_progress": min(1.0, len(costed) / MINIMUM_RESOLVED_TRADES),
            "time_requirement_passed": elapsed_days >= MINIMUM_SHADOW_DAYS,
            "coverage_current": coverage["fresh"],
            "trade_requirement_passed": len(costed) >= MINIMUM_RESOLVED_TRADES,
            "costed_pf_requirement": 1.05,
            "costed_pf_passed": pf_pass,
            "costed_net_positive": metrics["net_atr"] > 0,
            "cost_metadata_complete": metrics["cost_metadata_complete"],
            "checkpoint_parity_passed": checkpoint_parity["passed"],
            "mark_to_market_drawdown_passed": mark_to_market["passed"],
            "state_integrity_passed": integrity["passed"],
            "ledger_audit_passed": ledger_audit["passed"],
            "no_unresolved_operational_errors": not unresolved_errors,
            "historical_research_gate_passed": research_gate["passed"],
            "eligible_for_practice_review": bool(
                research_gate["passed"]
                and elapsed_days >= MINIMUM_SHADOW_DAYS
                and coverage["fresh"]
                and len(costed) >= MINIMUM_RESOLVED_TRADES
                and pf_pass
                and metrics["net_atr"] > 0
                and metrics["cost_metadata_complete"]
                and checkpoint_parity["passed"]
                and mark_to_market["passed"]
                and integrity["passed"]
                and ledger_audit["passed"]
                and not unresolved_errors
            ),
        },
        "cost_method": {
            "spread": "embedded in recorded bid/ask entry and executable exit",
            "slippage_pips_per_side": SLIPPAGE_PIPS_PER_SIDE,
            "financing": "daily captured OANDA side rate and account financing schedule",
        },
        "trades": costed,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"shadow: days={elapsed_days:.2f}/{MINIMUM_SHADOW_DAYS:.2f} "
        f"trades={len(costed)}/{MINIMUM_RESOLVED_TRADES} "
        f"PF={metrics['profit_factor']} eligible="
        f"{report['shadow_gate']['eligible_for_practice_review']}"
    )
    print(f"Saved {report_path}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", default=str(DEFAULT_STATE))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    analyze(Path(args.state), Path(args.report))


if __name__ == "__main__":
    main()
