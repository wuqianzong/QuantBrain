from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from quantbrain.control import StrategyControlStore


class StrategyControlStoreTests(unittest.TestCase):
    def test_defaults_are_entry_safe_and_contain_no_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "control.json"
            state = StrategyControlStore(path).load()
            serialized = path.read_text(encoding="utf-8")
        self.assertFalse(state["strategies"]["profile_1"]["enabled"])
        self.assertFalse(state["strategies"]["profile_2"]["enabled"])
        self.assertFalse(state["practice_execution_enabled"])
        self.assertNotIn("token", serialized.lower())
        self.assertNotIn("account_id", serialized.lower())

    def test_update_is_persistent_validated_and_audited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "control.json"
            store = StrategyControlStore(path)
            store.load()
            changed = store.update_strategy(
                "profile_1",
                {"enabled": True, "parameters": {"units": 2500, "risk_multiplier": 0.5}},
            )
            loaded = store.load()
            audit = [json.loads(line) for line in store.audit_path.read_text().splitlines()]
        self.assertEqual(changed["revision"], 1)
        self.assertEqual(loaded["strategies"]["profile_1"]["parameters"]["units"], 2500)
        self.assertEqual(audit[0]["strategy_id"], "profile_1")
        self.assertIn("record_sha256", audit[0])

    def test_practice_execution_switch_is_persistent_and_audited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = StrategyControlStore(Path(directory) / "control.json")
            store.load()
            changed = store.set_practice_execution(True)
            loaded = store.load()
            audit = [json.loads(line) for line in store.audit_path.read_text().splitlines()]
        self.assertTrue(changed["practice_execution_enabled"])
        self.assertTrue(loaded["practice_execution_enabled"])
        self.assertEqual(audit[-1]["control"], "practice_execution_enabled")
        self.assertTrue(audit[-1]["after"])

    def test_v1_migration_preserves_strategy_switches_and_defaults_execution_off(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "control.json"
            legacy = {
                "schema_version": 1,
                "revision": 7,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "strategies": {
                    "profile_1": {"enabled": True, "parameters": {"units": 1000.0, "risk_multiplier": 1.0}},
                    "profile_2": {"enabled": True, "parameters": {"units": 1000.0, "risk_multiplier": 1.0}},
                    "profile_5_h3_shadow": {"enabled": False, "parameters": {"poll_seconds": 300.0}},
                },
            }
            path.write_text(json.dumps(legacy), encoding="utf-8")
            migrated = StrategyControlStore(path).load()
        self.assertEqual(migrated["schema_version"], 2)
        self.assertTrue(migrated["strategies"]["profile_1"]["enabled"])
        self.assertTrue(migrated["strategies"]["profile_2"]["enabled"])
        self.assertFalse(migrated["practice_execution_enabled"])

    def test_rejects_unknown_and_out_of_range_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = StrategyControlStore(Path(directory) / "control.json")
            store.load()
            with self.assertRaisesRegex(ValueError, "invalid parameters"):
                store.update_strategy("profile_1", {"parameters": {"stop_atr": 9}})
            with self.assertRaisesRegex(ValueError, "between 0.1 and 3"):
                store.update_strategy("profile_2", {"parameters": {"risk_multiplier": 4}})

    def test_unchanged_strategy_update_does_not_create_false_audit_event(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = StrategyControlStore(Path(directory) / "control.json")
            initial = store.load()
            unchanged = store.update_strategy("profile_1", {"enabled": False})
        self.assertEqual(unchanged["revision"], initial["revision"])
        self.assertFalse(store.audit_path.exists())


if __name__ == "__main__":
    unittest.main()
