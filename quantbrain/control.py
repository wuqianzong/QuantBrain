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
from dataclasses import asdict, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from quantbrain.fileio import replace_file
from quantbrain.strategies.rule_based_trend import RuleBasedTrendConfig
from quantbrain.strategies.rule_based_trend_exits import RuleBasedExitConfig
from quantbrain.strategies.rule_based_trend_presets import RuleBasedAddonConfig


CONTROL_SCHEMA_VERSION = 8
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
        "account_assignments": {"rule_based": None},
        "pair_profiles": {},
        "strategies": {
            "profile_1": {
                "enabled": False,
                "parameters": {},
            },
            "profile_2": {
                "enabled": False,
                "parameters": {},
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

    def configure_account_assignments(self, rule_account_id: str) -> dict[str, Any]:
        """Set the initial rule account without replacing an operator selection."""

        with self._lock:
            state = self.load()
            if state["account_assignments"]["rule_based"] is not None:
                return deepcopy(state)
            state["account_assignments"]["rule_based"] = rule_account_id
            state["revision"] = int(state["revision"]) + 1
            state["updated_at"] = _now()
            self._write(state)
            return deepcopy(state)

    def set_rule_account(
        self, account_id: str, *, actor: str = "local-console"
    ) -> dict[str, Any]:
        if not isinstance(account_id, str) or not account_id.strip():
            raise ValueError("account_id must be a non-empty string")
        with self._lock:
            state = self.load()
            before = state["account_assignments"]["rule_based"]
            if before == account_id:
                return deepcopy(state)
            state["account_assignments"]["rule_based"] = account_id
            state["practice_execution_enabled"] = False
            state["revision"] = int(state["revision"]) + 1
            state["updated_at"] = _now()
            self._write(state)
            self._append_audit(
                {
                    "schema_version": 1,
                    "revision": state["revision"],
                    "changed_at": state["updated_at"],
                    "actor": actor,
                    "control": "rule_based_account",
                    "before": before,
                    "after": account_id,
                    "practice_execution_after": False,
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

    def configure_rule_pairs(
        self, pairs: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, Any]:
        """Merge configured pair defaults without overwriting saved controls."""

        with self._lock:
            state = self.load()
            before = deepcopy(state["pair_profiles"])
            merged: dict[str, Any] = {}
            for instrument, defaults in pairs.items():
                saved = before.get(instrument, {})
                merged[instrument] = {}
                for profile_id, profile_defaults in defaults.items():
                    entry = deepcopy(saved.get(profile_id, profile_defaults))
                    params = entry.setdefault("parameters", {})
                    if "addon" not in params:
                        params["addon"] = deepcopy(
                            profile_defaults.get("parameters", {}).get(
                                "addon", asdict(RuleBasedAddonConfig())
                            )
                        )
                    merged[instrument][profile_id] = entry
            state["pair_profiles"] = merged
            self._validate_pair_profiles(merged)
            if merged != before:
                state["revision"] = int(state["revision"]) + 1
                state["updated_at"] = _now()
                self._write(state)
                self._append_audit(
                    {
                        "schema_version": 1,
                        "revision": state["revision"],
                        "changed_at": state["updated_at"],
                        "actor": "pair-registry-sync",
                        "control": "pair_profiles",
                        "before": before,
                        "after": merged,
                    }
                )
            return deepcopy(state)

    def update_pair_profile(
        self,
        instrument: str,
        profile: int,
        update: Mapping[str, Any],
        *,
        actor: str = "local-console",
    ) -> dict[str, Any]:
        profile_id = f"profile_{profile}"
        unknown = set(update) - {"enabled", "parameters"}
        if unknown:
            raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")
        with self._lock:
            state = self.load()
            pairs = state["pair_profiles"]
            if instrument not in pairs or profile_id not in pairs[instrument]:
                raise ValueError(f"unknown pair profile: {instrument} P{profile}")
            before = deepcopy(pairs[instrument][profile_id])
            candidate = deepcopy(before)
            if "enabled" in update:
                if not isinstance(update["enabled"], bool):
                    raise ValueError("enabled must be true or false")
                candidate["enabled"] = update["enabled"]
            if "parameters" in update:
                supplied = update["parameters"]
                if not isinstance(supplied, Mapping):
                    raise ValueError("parameters must be an object")
                unknown_parameters = set(supplied) - {
                    "units", "exit_threshold_scale", "entries", "exits", "addon"
                }
                if unknown_parameters:
                    raise ValueError(
                        "unsupported pair parameters: "
                        + ", ".join(sorted(unknown_parameters))
                    )
                for name in ("units", "exit_threshold_scale"):
                    if name in supplied:
                        candidate["parameters"][name] = supplied[name]
                for group in ("entries", "exits", "addon"):
                    if group in supplied:
                        values = supplied[group]
                        if not isinstance(values, Mapping):
                            raise ValueError(f"{group} must be an object")
                        candidate["parameters"][group].update(values)
            self._validate_pair_profile(candidate)
            if candidate == before:
                return deepcopy(state)
            state["pair_profiles"][instrument][profile_id] = candidate
            state["revision"] = int(state["revision"]) + 1
            state["updated_at"] = _now()
            self._write(state)
            self._append_audit(
                {
                    "schema_version": 1,
                    "revision": state["revision"],
                    "changed_at": state["updated_at"],
                    "actor": actor,
                    "instrument": instrument,
                    "profile": profile,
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
        replace_file(temporary, self.path)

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
        assignments = state.get("account_assignments")
        if not isinstance(assignments, Mapping) or set(assignments) != {"rule_based"}:
            raise ValueError("control file has invalid account assignments")
        selected = assignments["rule_based"]
        if selected is not None and (not isinstance(selected, str) or not selected):
            raise ValueError("rule_based account assignment must be a string or null")
        cls._validate_pair_profiles(state.get("pair_profiles"))
        strategies = state.get("strategies")
        if not isinstance(strategies, Mapping) or set(strategies) != set(STRATEGY_IDS):
            raise ValueError("control file has an invalid strategy set")
        for strategy_id in STRATEGY_IDS:
            cls._validate_strategy(strategy_id, strategies[strategy_id])

    def _migrate(self, state: Any) -> dict[str, Any]:
        if not isinstance(state, dict):
            raise ValueError("strategy control state must be an object")
        if state.get("schema_version") in {1, 2, 3, 4, 5, 6, 7}:
            migrated = deepcopy(state)
            previous_version = int(migrated["schema_version"])
            if previous_version <= 3:
                for profiles in migrated.get("pair_profiles", {}).values():
                    for profile in profiles.values():
                        self._split_legacy_multiplier(profile.get("parameters", {}))
            if previous_version <= 5:
                for profiles in migrated.get("pair_profiles", {}).values():
                    for profile in profiles.values():
                        parameters = profile.get("parameters", {})
                        entries = parameters.get("entries", {})
                        for name, value in asdict(RuleBasedTrendConfig()).items():
                            entries.setdefault(name, value)
            if previous_version <= 7:
                for profiles in migrated.get("pair_profiles", {}).values():
                    for profile in profiles.values():
                        parameters = profile.get("parameters", {})
                        addon = parameters.setdefault("addon", {})
                        for name, value in asdict(RuleBasedAddonConfig()).items():
                            addon.setdefault(name, value)
            for strategy_id in ("profile_1", "profile_2"):
                strategy = migrated.get("strategies", {}).get(strategy_id, {})
                if isinstance(strategy, dict):
                    strategy["parameters"] = {}
            migrated["schema_version"] = CONTROL_SCHEMA_VERSION
            migrated.setdefault("practice_execution_enabled", False)
            migrated.setdefault("account_assignments", {"rule_based": None})
            migrated.setdefault("pair_profiles", {})
            migrated["updated_at"] = _now()
            self._write(migrated)
            self._append_audit(
                {
                    "schema_version": 1,
                    "revision": migrated.get("revision", 0),
                    "changed_at": migrated["updated_at"],
                    "actor": "automatic-migration",
                    "control": "schema_version",
                    "before": previous_version,
                    "after": CONTROL_SCHEMA_VERSION,
                }
            )
            return migrated
        return state

    @staticmethod
    def _split_legacy_multiplier(parameters: Any) -> None:
        """Preserve old submitted units while separating exit calibration."""

        if not isinstance(parameters, dict) or "risk_multiplier" not in parameters:
            return
        multiplier = float(parameters.pop("risk_multiplier"))
        parameters["units"] = float(parameters.get("units", 1000.0)) * multiplier
        parameters["exit_threshold_scale"] = multiplier

    @classmethod
    def _validate_pair_profiles(cls, value: Any) -> None:
        if not isinstance(value, Mapping):
            raise ValueError("pair_profiles must be an object")
        for instrument, profiles in value.items():
            if not isinstance(instrument, str) or "_" not in instrument:
                raise ValueError("invalid pair instrument")
            if not isinstance(profiles, Mapping) or set(profiles) != {
                "profile_1", "profile_2"
            }:
                raise ValueError(f"invalid profile set for {instrument}")
            for profile in profiles.values():
                cls._validate_pair_profile(profile)

    @classmethod
    def _validate_pair_profile(cls, value: Any) -> None:
        if not isinstance(value, Mapping) or set(value) != {"enabled", "parameters"}:
            raise ValueError("invalid pair-profile configuration")
        if not isinstance(value["enabled"], bool):
            raise ValueError("enabled must be true or false")
        parameters = value["parameters"]
        if not isinstance(parameters, Mapping) or set(parameters) != {
            "units", "exit_threshold_scale", "entries", "exits", "addon"
        }:
            raise ValueError("invalid pair-profile parameters")
        cls._number(parameters["units"], "units", 1.0, 1_000_000.0)
        cls._number(
            parameters["exit_threshold_scale"], "exit_threshold_scale", 0.1, 3.0
        )
        entries = parameters["entries"]
        exits = parameters["exits"]
        addon = parameters["addon"]
        if not isinstance(entries, Mapping) or set(entries) != {
            item.name for item in fields(RuleBasedTrendConfig)
        }:
            raise ValueError("invalid pair-profile entry parameters")
        if not isinstance(exits, Mapping) or set(exits) != {
            item.name for item in fields(RuleBasedExitConfig)
        }:
            raise ValueError("invalid pair-profile exit parameters")
        if not isinstance(addon, Mapping) or set(addon) != {
            item.name for item in fields(RuleBasedAddonConfig)
        }:
            raise ValueError("invalid pair-profile addon parameters")
        cls._number(addon["min_h4_adx"], "min_h4_adx", 1.0, 100.0)
        cls._number(addon["size_ratio"], "size_ratio", 0.05, 1.0)
        cls._number(addon["exit_scale_ratio"], "exit_scale_ratio", 0.05, 1.0)
        RuleBasedTrendConfig(**entries)
        RuleBasedExitConfig(**exits)
        RuleBasedAddonConfig(**addon)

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
        expected = set() if strategy_id in {"profile_1", "profile_2"} else {"poll_seconds"}
        if set(parameters) != expected:
            raise ValueError(f"invalid parameters for {strategy_id}")
        if strategy_id == "profile_5_h3_shadow":
            cls._number(parameters["poll_seconds"], "poll_seconds", 60.0, 3600.0)
