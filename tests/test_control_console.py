from __future__ import annotations

import hashlib
import tempfile
import unittest
from dataclasses import fields, replace
import os
from pathlib import Path
from unittest.mock import patch

from quantbrain.brokers.oanda import OandaConfig
from quantbrain.control import StrategyControlStore
from quantbrain.services.control_console import (
    ConsoleApplication,
    PracticeStrategySupervisor,
    STATIC_DIR,
    _account_state_path,
    _account_key,
    _masked_account_id,
    _InstanceLock,
    _validate_loopback,
    build_application,
)
from quantbrain.services.oanda_h3_shadow import OandaH3ShadowSettings
from quantbrain.services.oanda_rule_based_trend import RuleBasedOandaSettings
from quantbrain.strategies.rule_based_trend import RuleBasedTrendConfig
from quantbrain.strategies.rule_based_trend_exits import RuleBasedExitConfig


class FakeBroker:
    name = "oanda"

    def __init__(self, allow_orders: bool, environment: str = "practice") -> None:
        self.config = OandaConfig(
            account_id="001-999-1234567-001",
            api_token="not-a-real-token",
            environment=environment,
            allow_order_submission=allow_orders,
        )

    def get_account_summary(self):
        return {
            "alias": "QuantBrain Mock",
            "currency": "USD",
            "balance": "100000.00",
            "NAV": "100123.45",
            "unrealizedPL": "123.45",
            "openTradeCount": 2,
            "pendingOrderCount": 1,
            "hedgingEnabled": False,
            "lastTransactionID": "3",
        }

    def get_transactions_since(self, transaction_id):
        return {"lastTransactionID": "3", "transactions": []}

    def get_open_trades(self):
        return [
            {
                "id": "11",
                "instrument": "EUR_USD",
                "price": "1.14524",
                "openTime": "2026-09-22T13:30:35Z",
                "currentUnits": "-1000",
                "unrealizedPL": "6.27",
                "clientExtensions": {"comment": "QuantBrain|m=63834|p=2"},
                "stopLossOrder": {"price": "1.14793"},
                "takeProfitOrder": {"price": "1.12524"},
            },
            {
                "id": "20",
                "instrument": "USD_JPY",
                "price": "150.00",
                "openTime": "2026-09-20T00:00:00Z",
                "currentUnits": "500",
                "unrealizedPL": "-2.10",
            },
        ]

    def get_pending_orders(self):
        return []


class MultiAccountFakeBroker(FakeBroker):
    def __init__(self, *, open_trades=None) -> None:
        super().__init__(True)
        self._open_trades = list(open_trades or [])

    def get_authorized_accounts(self):
        return [
            {"id": "001-999-1234567-001"},
            {"id": "001-999-1234567-002"},
        ]

    def get_account_summary(self):
        suffix = self.config.account_id.rsplit("-", 1)[-1]
        return {
            "alias": "Primary SGD" if suffix == "001" else "QuantBrain-Demo-USD-v20",
            "currency": "SGD" if suffix == "001" else "USD",
            "balance": "100000.00",
            "NAV": "100000.00",
            "unrealizedPL": "0.00",
            "openTradeCount": len(self._open_trades),
            "pendingOrderCount": 0,
            "hedgingEnabled": False,
        }

    def get_open_trades(self):
        return list(self._open_trades)


class ControlConsoleTests(unittest.TestCase):
    def test_account_status_names_and_masks_practice_account(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            broker = FakeBroker(True)
            shadow = FakeBroker(False)
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                shadow,  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            account = supervisor.account_status()
        self.assertEqual(account["name"], "QuantBrain Mock")
        self.assertEqual(account["account_id"], "••••-001"[-8:])
        self.assertEqual(account["environment"], "PRACTICE")
        self.assertFalse(account["orders_enabled"])

    def test_console_update_wakes_validated_store(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            app = ConsoleApplication(supervisor, token="test-token")
            state = app.update_strategy(
                "profile_2", {"enabled": True}
            )
        self.assertTrue(state["strategies"]["profile_2"]["enabled"])
        self.assertEqual(state["strategies"]["profile_2"]["parameters"], {})

    def test_console_updates_one_pair_profile_without_disabling_exits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            app = ConsoleApplication(supervisor, token="test-token")
            state = app.update_pair_profile(
                "EUR_USD",
                1,
                {"enabled": False, "parameters": {"units": 1750}},
            )
            activity = supervisor.public_status()["activity"][0]
        pair = state["pair_profiles"]["EUR_USD"]["profile_1"]
        self.assertFalse(pair["enabled"])
        self.assertEqual(pair["parameters"]["units"], 1750)
        self.assertIn("entries disabled", activity["message"])
        self.assertIn("exits", (STATIC_DIR / "index.html").read_text().lower())

    def test_execution_switch_updates_store_and_practice_broker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            broker = FakeBroker(False)
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            app = ConsoleApplication(supervisor, token="test-token")
            state = app.set_practice_execution({"enabled": True})
        self.assertTrue(state["practice_execution_enabled"])
        self.assertTrue(broker.config.allow_order_submission)

    def test_console_rejects_non_loopback_bind(self) -> None:
        _validate_loopback("127.0.0.1")
        _validate_loopback("::1")
        with self.assertRaisesRegex(ValueError, "loopback"):
            _validate_loopback("0.0.0.0")

    def test_account_mask_never_returns_long_identifier(self) -> None:
        self.assertEqual(_masked_account_id("123456789"), "••••6789")

    def test_live_account_key_is_separate_without_changing_legacy_practice_key(self) -> None:
        account_id = "001-999-1234567-001"
        legacy = hashlib.sha256(account_id.encode("utf-8")).hexdigest()[:16]
        self.assertEqual(_account_key("practice", account_id), legacy)
        self.assertNotEqual(_account_key("live", account_id), legacy)

    def test_subaccount_state_path_is_isolated(self) -> None:
        base = Path("logs/oanda_rule_based_state.json")
        self.assertEqual(_account_state_path(base, "primary", "primary"), base)
        self.assertNotEqual(_account_state_path(base, "sub-002", "primary"), base)

    def test_switching_rule_account_is_persistent_safe_and_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            broker = MultiAccountFakeBroker()
            store = StrategyControlStore(Path(directory) / "control.json")
            settings = RuleBasedOandaSettings(
                state_path=Path(directory) / "rule.json"
            )
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                store,
                settings,
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            store.set_practice_execution(True)
            broker.config = replace(broker.config, allow_order_submission=True)
            state = supervisor.set_rule_account("001-999-1234567-002")

        self.assertEqual(broker.config.account_id, "001-999-1234567-002")
        # Broker writes stay available for protective exits; only entries are off.
        self.assertTrue(broker.config.allow_order_submission)
        self.assertFalse(state["practice_execution_enabled"])
        self.assertFalse(supervisor._rule_trader.settings.entry_submission_enabled)
        self.assertEqual(
            state["account_assignments"]["rule_based"],
            "001-999-1234567-002",
        )
        self.assertNotEqual(supervisor._rule_trader.settings.state_path, settings.state_path)

    def test_live_instance_starts_disarmed_and_rejects_entry_enable_without_guard(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = StrategyControlStore(Path(directory) / "control.json")
            store.set_practice_execution(True)
            broker = FakeBroker(True, "live")
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                FakeBroker(False, "live"),  # type: ignore[arg-type]
                store,
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
                instance_id="live",
            )
            status = supervisor.public_status()
            with self.assertRaisesRegex(ValueError, "live entries are locked"):
                supervisor.set_practice_execution(True)

        self.assertFalse(status["control"]["practice_execution_enabled"])
        self.assertTrue(broker.config.allow_order_submission)
        self.assertFalse(supervisor._rule_trader.settings.entry_submission_enabled)
        self.assertTrue(status["instance"]["live"])

    def test_live_guard_allows_entries_and_propagates_unit_cap(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(True, "live"),  # type: ignore[arg-type]
                FakeBroker(False, "live"),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
                instance_id="live",
                live_trading_allowed=True,
                maximum_order_units=1000,
            )
            state = supervisor.set_practice_execution(True)

        self.assertTrue(state["practice_execution_enabled"])
        self.assertTrue(supervisor._rule_trader.settings.entry_submission_enabled)
        self.assertEqual(supervisor._rule_trader.settings.maximum_order_units, 1000)

    def test_instance_lock_prevents_duplicate_process_for_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "console.lock"
            first, second = _InstanceLock(path), _InstanceLock(path)
            first.acquire()
            try:
                with self.assertRaisesRegex(ValueError, "another console instance"):
                    second.acquire()
            finally:
                first.close()

    def test_live_application_uses_isolated_runtime_and_starts_entry_disarmed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            environment = {
                "OANDA_ACCOUNT_ID": "live-account",
                "OANDA_API_TOKEN": "live-token",
                "OANDA_ENVIRONMENT": "live",
                "QB_INSTANCE_ID": "live-test",
                "QB_RUNTIME_DIR": directory,
                "QB_LOG_DIR": directory,
            }
            with patch.dict(os.environ, environment, clear=True):
                app = build_application()
                control = app.supervisor.store.load()

        self.assertEqual(app.supervisor.environment, "live")
        self.assertFalse(app.supervisor.live_trading_allowed)
        self.assertFalse(control["practice_execution_enabled"])
        self.assertEqual(app.supervisor.store.path.parent, Path(directory))

    def test_live_application_requires_unit_cap_before_server_guard_can_arm(self) -> None:
        environment = {
            "OANDA_ACCOUNT_ID": "live-account",
            "OANDA_API_TOKEN": "live-token",
            "OANDA_ENVIRONMENT": "live",
            "QB_LIVE_TRADING_ALLOWED": "true",
            "QB_LIVE_TRADING_CONFIRMATION": "I_UNDERSTAND_LIVE_ORDERS",
        }
        with patch.dict(os.environ, environment, clear=True):
            with self.assertRaisesRegex(ValueError, "QB_LIVE_MAX_ORDER_UNITS"):
                build_application()

    def test_switching_rule_account_is_blocked_while_current_account_has_trades(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            broker = MultiAccountFakeBroker(open_trades=[{"id": "11"}])
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            with self.assertRaisesRegex(ValueError, "close all trades"):
                supervisor.set_rule_account("001-999-1234567-002")

        self.assertEqual(broker.config.account_id, "001-999-1234567-001")

    def test_strategy_switches_save_immediately_and_run_does_not_enable(self) -> None:
        source = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn("addEventListener('change'", source)
        self.assertIn("JSON.stringify({enabled: requested})", source)
        self.assertNotIn(">Save parameters</button>", source)
        self.assertIn("Live activity", source)
        self.assertIn("P1/P2 Markets", source)
        self.assertIn("renderRulePairs", source)
        self.assertIn("Strategy Settings", source)
        self.assertIn("P1/P2 OANDA account", source)
        self.assertIn("/api/accounts/rule_based", source)
        self.assertIn("open-settings", source)
        self.assertTrue(
            'id="open-strategies"' in source or ">Strategies</button>" in source
        )
        self.assertIn("settingsDialog.showModal()", source)
        self.assertNotIn("Profile 5 H3", source)
        self.assertIn("`ENTRY ${config.enabled ? 'ON' : 'OFF'}`", source)
        self.assertIn("Exit engine checked", source)
        self.assertIn("exit_threshold_scale", source)
        self.assertNotIn("Portfolio risk scale", source)
        self.assertNotIn("Portfolio unit baseline", source)
        self.assertNotIn("JSON.stringify({enabled:card.querySelector", source)

    def test_every_editable_pair_parameter_has_embedded_help(self) -> None:
        source = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        parameter_names = {
            "units",
            "exit_threshold_scale",
            *(item.name for item in fields(RuleBasedTrendConfig)),
            *(item.name for item in fields(RuleBasedExitConfig)),
        }
        self.assertIn('id="parameter-help-dialog"', source)
        self.assertIn("className = 'parameter-info'", source)
        self.assertIn("openParameterHelp(group, name, input)", source)
        for name in parameter_names:
            self.assertIn(f"{name}: manual(", source, name)

    def test_supervisor_activity_feed_summarizes_rule_outcome(self) -> None:
        result = {
            "scope": "H4",
            "instrument": "EUR_USD",
            "quote_time": "2026-09-07T06:00:00Z",
            "entry_results": {
                "profile_1": {"status": "CRITERIA_NOT_MET"},
                "profile_2": {"status": "ENTRY_DISABLED"},
            },
            "risk_management": {"open_positions_checked": 1},
            "actions": [],
        }
        message, details = PracticeStrategySupervisor._completed_activity(
            "rule_based", result
        )
        self.assertIn("P1: criteria not met", message)
        self.assertIn("P2: entry off", message)
        self.assertIn("1 open position(s) checked", message)
        self.assertEqual(details["scope"], "H4")

    def test_multi_currency_activity_names_each_exit_check_outcome(self) -> None:
        message, details = PracticeStrategySupervisor._completed_activity(
            "rule_based",
            {
                "instruments": {
                    "EUR_USD": {
                        "risk_management": {
                            "open_positions_checked": 1,
                            "exit_actions_created": 0,
                        }
                    },
                    "USD_JPY": {
                        "risk_management": {
                            "open_positions_checked": 1,
                            "exit_actions_created": 1,
                        }
                    },
                },
                "instrument_errors": {},
                "risk_management": {"open_positions_checked": 2},
                "exit_checks": [{"instrument": "EUR_USD", "status": "HELD"}],
                "actions": [{"kind": "EXIT_REPLACE", "instrument": "USD_JPY"}],
            },
        )

        self.assertIn("EUR/USD 1 checked, protection retained", message)
        self.assertIn("USD/JPY 1 checked, 1 changed", message)
        self.assertEqual(details["exit_checks"][0]["status"], "HELD")

    def test_public_status_exposes_bounded_activity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            supervisor.record_activity("rule_based", "INFO", "Cycle complete")
            status = supervisor.public_status()
        self.assertEqual(status["activity"][0]["message"], "Cycle complete")
        self.assertEqual(status["rule_pairs"]["mode"], "SINGLE_CURRENCY")
        self.assertEqual(status["rule_pairs"]["pairs"][0]["instrument"], "EUR_USD")
        self.assertIn("performance_monitor", status)

    def test_console_performance_capture_is_durable_and_account_scoped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(root / "control.json"),
                RuleBasedOandaSettings(state_path=root / "rule.json"),
                OandaH3ShadowSettings(state_path=root / "shadow.json"),
                performance_state_path=root / "performance.json",
                forward_ledger_path=root / "forward.jsonl",
                performance_bootstrap_transaction_id="1",
            )
            supervisor._capture_performance(force=True)
            status = supervisor.performance_monitor_status()
            ledger = (root / "forward.jsonl").read_text()

        self.assertTrue(status["healthy"])
        self.assertEqual(status["last_transaction_id"], "3")
        self.assertIn("performance.account.snapshot", ledger)
        self.assertNotIn("001-999-1234567-001", ledger)

    def test_open_positions_reports_managed_and_unmanaged_trades(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            positions = supervisor.open_positions()
        managed = next(p for p in positions if p["trade_id"] == "11")
        unmanaged = next(p for p in positions if p["trade_id"] == "20")
        self.assertEqual(managed["side"], "SELL")
        self.assertEqual(managed["units"], 1000.0)
        self.assertEqual(managed["profile"], 2)
        self.assertTrue(managed["managed"])
        self.assertEqual(managed["stop_loss"], 1.14793)
        self.assertEqual(managed["take_profit"], 1.12524)
        self.assertEqual(unmanaged["side"], "BUY")
        self.assertFalse(unmanaged["managed"])
        self.assertIsNone(unmanaged["profile"])

    def test_exit_management_actions_produce_readable_activity_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            supervisor._record_exit_activity(
                [
                    {
                        "kind": "EXIT_REPLACE",
                        "trade_id": "11",
                        "reason": "trailing_lock",
                        "stop_loss": 1.145,
                        "take_profit": 1.125,
                    },
                    {
                        "kind": "EXIT_CLOSE",
                        "trade_id": "11",
                        "reason": "stop_hit",
                        "dry_run": True,
                    },
                    {"kind": "ENTRY", "profile": 2},
                ]
            )
            status = supervisor.public_status()
        exit_entries = [item for item in status["activity"] if item["source"] == "exit_management"]
        entry_entries = [item for item in status["activity"] if item["source"] == "entry_management"]
        self.assertEqual(len(exit_entries), 2)
        self.assertEqual(len(entry_entries), 1)
        self.assertIn("stop-loss 1.145", exit_entries[1]["message"])
        self.assertIn("trade 11", exit_entries[0]["message"])
        self.assertIn("[dry run]", exit_entries[0]["message"])

    def test_direct_file_mode_stops_before_api_refresh(self) -> None:
        source = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        guard = source.index("window.location.protocol === 'file:'")
        backend_branch = source.index("} else {", guard)
        first_fetch = source.index("fetch('/api/status'", backend_branch)
        self.assertLess(guard, backend_branch)
        self.assertLess(backend_branch, first_fetch)
        self.assertIn("It cannot run as a file opened directly from Finder", source)


if __name__ == "__main__":
    unittest.main()
