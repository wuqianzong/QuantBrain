from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from quantbrain.control import StrategyControlStore
from quantbrain.strategies.rule_based_trend import RuleBasedTrendConfig
from quantbrain.strategies.rule_based_trend_exits import RuleBasedExitConfig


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
                {"enabled": True},
            )
            loaded = store.load()
            audit = [json.loads(line) for line in store.audit_path.read_text().splitlines()]
        self.assertEqual(changed["revision"], 1)
        self.assertEqual(loaded["strategies"]["profile_1"]["parameters"], {})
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

    def test_rule_account_assignment_persists_and_disables_execution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = StrategyControlStore(Path(directory) / "control.json")
            store.configure_account_assignments("practice-001")
            store.set_practice_execution(True)
            changed = store.set_rule_account("practice-002")
            audit = [json.loads(line) for line in store.audit_path.read_text().splitlines()]
        self.assertEqual(
            changed["account_assignments"]["rule_based"], "practice-002"
        )
        self.assertFalse(changed["practice_execution_enabled"])
        self.assertEqual(audit[-1]["control"], "rule_based_account")

    def test_v1_migration_preserves_strategy_switches_and_defaults_execution_off(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "control.json"
            legacy = {
                "schema_version": 1,
                "revision": 7,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "strategies": {
                    "profile_1": {"enabled": True, "parameters": {"units": 1000.0, "risk_multiplier": 0.5}},
                    "profile_2": {"enabled": True, "parameters": {"units": 1000.0, "risk_multiplier": 1.0}},
                    "profile_5_h3_shadow": {"enabled": False, "parameters": {"poll_seconds": 300.0}},
                },
            }
            path.write_text(json.dumps(legacy), encoding="utf-8")
            migrated = StrategyControlStore(path).load()
        self.assertEqual(migrated["schema_version"], 8)
        self.assertTrue(migrated["strategies"]["profile_1"]["enabled"])
        self.assertTrue(migrated["strategies"]["profile_2"]["enabled"])
        self.assertFalse(migrated["practice_execution_enabled"])
        self.assertEqual(migrated["strategies"]["profile_1"]["parameters"], {})

    def test_rejects_unknown_and_out_of_range_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = StrategyControlStore(Path(directory) / "control.json")
            store.load()
            with self.assertRaisesRegex(ValueError, "invalid parameters"):
                store.update_strategy("profile_1", {"parameters": {"stop_atr": 9}})
            with self.assertRaisesRegex(ValueError, "invalid parameters"):
                store.update_strategy("profile_2", {"parameters": {"exit_threshold_scale": 4}})

    def test_v3_pair_migration_splits_units_from_exit_scale(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "control.json"
            profile = {
                "enabled": True,
                "parameters": {
                    "units": 1333.3333333333333,
                    "risk_multiplier": 0.75,
                    "entries": asdict(RuleBasedTrendConfig()),
                    "exits": asdict(RuleBasedExitConfig()),
                },
            }
            legacy = {
                "schema_version": 3,
                "revision": 11,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "practice_execution_enabled": True,
                "pair_profiles": {
                    "USD_JPY": {"profile_1": profile, "profile_2": profile}
                },
                "strategies": {
                    "profile_1": {
                        "enabled": True,
                        "parameters": {"units": 1000.0, "risk_multiplier": 1.0},
                    },
                    "profile_2": {
                        "enabled": True,
                        "parameters": {"units": 1000.0, "risk_multiplier": 1.0},
                    },
                    "profile_5_h3_shadow": {
                        "enabled": False,
                        "parameters": {"poll_seconds": 300.0},
                    },
                },
            }
            path.write_text(json.dumps(legacy), encoding="utf-8")
            migrated = StrategyControlStore(path).load()

        parameters = migrated["pair_profiles"]["USD_JPY"]["profile_1"]["parameters"]
        self.assertEqual(migrated["schema_version"], 8)
        self.assertAlmostEqual(parameters["units"], 1000.0)
        self.assertEqual(parameters["exit_threshold_scale"], 0.75)

    def test_unchanged_strategy_update_does_not_create_false_audit_event(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = StrategyControlStore(Path(directory) / "control.json")
            initial = store.load()
            unchanged = store.update_strategy("profile_1", {"enabled": False})
        self.assertEqual(unchanged["revision"], initial["revision"])
        self.assertFalse(store.audit_path.exists())

    def test_pair_profile_entry_and_parameters_are_persistent_and_audited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = StrategyControlStore(Path(directory) / "control.json")
            profile = {
                "enabled": True,
                "parameters": {
                    "units": 1000.0,
                    "exit_threshold_scale": 1.0,
                    "entries": asdict(RuleBasedTrendConfig()),
                    "exits": asdict(RuleBasedExitConfig()),
                },
            }
            store.configure_rule_pairs(
                {"EUR_USD": {"profile_1": profile, "profile_2": profile}}
            )
            changed = store.update_pair_profile(
                "EUR_USD",
                1,
                {
                    "enabled": False,
                    "parameters": {
                        "units": 1250,
                        "entries": {"profile1_rsi_max": 66.0},
                        "exits": {"runner_profit_multiple": 18.0},
                    },
                },
            )
            loaded = store.load()["pair_profiles"]["EUR_USD"]
            audits = [json.loads(line) for line in store.audit_path.read_text().splitlines()]
        self.assertFalse(changed["pair_profiles"]["EUR_USD"]["profile_1"]["enabled"])
        self.assertEqual(loaded["profile_1"]["parameters"]["units"], 1250)
        self.assertEqual(loaded["profile_1"]["parameters"]["entries"]["profile1_rsi_max"], 66.0)
        self.assertEqual(loaded["profile_1"]["parameters"]["exits"]["runner_profit_multiple"], 18.0)
        self.assertEqual(loaded["profile_2"]["parameters"]["entries"]["profile1_rsi_max"], 68.0)
        self.assertEqual(audits[-1]["instrument"], "EUR_USD")
        self.assertEqual(audits[-1]["profile"], 1)


if __name__ == "__main__":
    unittest.main()
