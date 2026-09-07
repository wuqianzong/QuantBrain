"""Persistent, validated configuration for the local strategy console.

The control file contains no credentials.  Writes are atomic and every change
is appended to an audit journal so an operator can reconstruct when a strategy
was enabled or a position-size parameter changed.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


CONTROL_SCHEMA_VERSION = 2
STRATEGY_IDS = ("profile_1", "profile_2", "profile_5_h3_shadow")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def default_control_state() -> dict[str, Any]:
    now = _now()
    return {
        "schema_version": CONTROL_SCHEMA_VERSION,
        "revision": 0,
        "created_at": now,
        "updated_at": now,
        "practice_execution_enabled": False,
        "strategies": {
            "profile_1": {
                "enabled": False,
                "parameters": {"units": 1000.0, "risk_multiplier": 1.0},
            },
            "profile_2": {
                "enabled": False,
                "parameters": {"units": 1000.0, "risk_multiplier": 1.0},
            },
            "profile_5_h3_shadow": {
                "enabled": False,
                "parameters": {"poll_seconds": 300.0},
            },
        },
    }


class StrategyControlStore:
    """Thread-safe control state with strict allow-listed parameters."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self._lock = threading.RLock()

    @property
    def audit_path(self) -> Path:
        return self.path.with_suffix(".audit.jsonl")

    def load(self) -> dict[str, Any]:
        with self._lock:
            if not self.path.exists():
                state = default_control_state()
                self._write(state)
                return deepcopy(state)
            state = json.loads(self.path.read_text(encoding="utf-8"))
            state = self._migrate(state)
            self._validate_state(state)
            return deepcopy(state)

    def set_practice_execution(
        self, enabled: bool, *, actor: str = "local-console"
    ) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be true or false")
        with self._lock:
            state = self.load()
            before = bool(state["practice_execution_enabled"])
            if before == enabled:
                return deepcopy(state)
            state["practice_execution_enabled"] = enabled
            state["revision"] = int(state["revision"]) + 1
            state["updated_at"] = _now()
            self._write(state)
            self._append_audit(
                {
                    "schema_version": 1,
                    "revision": state["revision"],
                    "changed_at": state["updated_at"],
                    "actor": actor,
                    "control": "practice_execution_enabled",
                    "before": before,
                    "after": enabled,
                }
            )
            return deepcopy(state)

    def update_strategy(
        self,
        strategy_id: str,
        update: Mapping[str, Any],
        *,
        actor: str = "local-console",
    ) -> dict[str, Any]:
        if strategy_id not in STRATEGY_IDS:
            raise ValueError(f"unknown strategy: {strategy_id}")
        unknown = set(update) - {"enabled", "parameters"}
        if unknown:
            raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")
        with self._lock:
            state = self.load()
            before = deepcopy(state["strategies"][strategy_id])
            candidate = deepcopy(before)
            if "enabled" in update:
                if not isinstance(update["enabled"], bool):
                    raise ValueError("enabled must be true or false")
                candidate["enabled"] = update["enabled"]
            if "parameters" in update:
                supplied = update["parameters"]
                if not isinstance(supplied, Mapping):
                    raise ValueError("parameters must be an object")
                candidate["parameters"].update(supplied)
            self._validate_strategy(strategy_id, candidate)
            if candidate == before:
                return deepcopy(state)
            state["strategies"][strategy_id] = candidate
            state["revision"] = int(state["revision"]) + 1
            state["updated_at"] = _now()
            self._write(state)
            self._append_audit(
                {
                    "schema_version": 1,
                    "revision": state["revision"],
                    "changed_at": state["updated_at"],
                    "actor": actor,
                    "strategy_id": strategy_id,
                    "before": before,
                    "after": candidate,
                }
            )
            return deepcopy(state)

    def _write(self, state: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        temporary.replace(self.path)

    def _append_audit(self, record: Mapping[str, Any]) -> None:
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(record, sort_keys=True, separators=(",", ":"))
        envelope = {
            **record,
            "record_sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
        }
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(envelope, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    @classmethod
    def _validate_state(cls, state: Mapping[str, Any]) -> None:
        if state.get("schema_version") != CONTROL_SCHEMA_VERSION:
            raise ValueError("unsupported strategy control schema")
        if not isinstance(state.get("revision"), int) or int(state["revision"]) < 0:
            raise ValueError("control revision must be a non-negative integer")
        if not isinstance(state.get("practice_execution_enabled"), bool):
            raise ValueError("practice_execution_enabled must be true or false")
        strategies = state.get("strategies")
        if not isinstance(strategies, Mapping) or set(strategies) != set(STRATEGY_IDS):
            raise ValueError("control file has an invalid strategy set")
        for strategy_id in STRATEGY_IDS:
            cls._validate_strategy(strategy_id, strategies[strategy_id])

    def _migrate(self, state: Any) -> dict[str, Any]:
        if not isinstance(state, dict):
            raise ValueError("strategy control state must be an object")
        if state.get("schema_version") == 1:
            migrated = deepcopy(state)
            migrated["schema_version"] = CONTROL_SCHEMA_VERSION
            migrated["practice_execution_enabled"] = False
            migrated["updated_at"] = _now()
            self._write(migrated)
            self._append_audit(
                {
                    "schema_version": 1,
                    "revision": migrated.get("revision", 0),
                    "changed_at": migrated["updated_at"],
                    "actor": "automatic-migration",
                    "control": "schema_version",
                    "before": 1,
                    "after": CONTROL_SCHEMA_VERSION,
                }
            )
            return migrated
        return state

    @staticmethod
    def _number(value: Any, name: str, minimum: float, maximum: float) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a number")
        result = float(value)
        if not minimum <= result <= maximum:
            raise ValueError(f"{name} must be between {minimum:g} and {maximum:g}")
        return result

    @classmethod
    def _validate_strategy(cls, strategy_id: str, value: Any) -> None:
        if not isinstance(value, Mapping) or set(value) != {"enabled", "parameters"}:
            raise ValueError(f"invalid configuration for {strategy_id}")
        if not isinstance(value["enabled"], bool):
            raise ValueError("enabled must be true or false")
        parameters = value["parameters"]
        if not isinstance(parameters, Mapping):
            raise ValueError("parameters must be an object")
        expected = (
            {"units", "risk_multiplier"}
            if strategy_id in {"profile_1", "profile_2"}
            else {"poll_seconds"}
        )
        if set(parameters) != expected:
            raise ValueError(f"invalid parameters for {strategy_id}")
        if strategy_id in {"profile_1", "profile_2"}:
            cls._number(parameters["units"], "units", 1.0, 1_000_000.0)
            cls._number(parameters["risk_multiplier"], "risk_multiplier", 0.1, 3.0)
        else:
            cls._number(parameters["poll_seconds"], "poll_seconds", 60.0, 3600.0)
