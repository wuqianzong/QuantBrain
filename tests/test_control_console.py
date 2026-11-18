from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from http import HTTPStatus
import tempfile
import unittest
from dataclasses import fields, replace
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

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
    make_handler,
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

    closed_trade_requests = 0

    def get_closed_trades(self, count=50):
        self.closed_trade_requests += 1
        return [
            {
                "id": "11",
                "instrument": "EUR_USD",
                "price": "1.14524",
                "averageClosePrice": "1.13896",
                "openTime": "2026-09-22T13:30:35Z",
                "closeTime": "2026-09-23T17:50:27Z",
                "initialUnits": "-1000",
                "realizedPL": "7.9574",
                "financing": "0.0293",
                "clientExtensions": {"comment": "QuantBrain|m=63834|p=2"},
                "stopLossOrder": {"price": "1.13774", "state": "FILLED"},
                "takeProfitOrder": {"price": "1.13229", "state": "CANCELLED"},
            },
            {
                "id": "5",
                "instrument": "EUR_USD",
                "price": "1.15418",
                "averageClosePrice": "1.15408",
                "openTime": "2026-09-14T10:40:11Z",
                "closeTime": "2026-09-14T10:40:12Z",
                "initialUnits": "1",
                "realizedPL": "-0.0001",
            },
        ]


    transaction_requests = 0

    def get_transaction(self, transaction_id):
        self.transaction_requests += 1
        return {
            "11": {"id": "11", "type": "ORDER_FILL", "orderID": "10"},
            "10": {"id": "10", "type": "MARKET_ORDER", "stopLossOnFill": {"price": "1.14793"}},
        }[str(transaction_id)]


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

    def test_authorized_accounts_includes_financial_metrics_for_subaccounts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                MultiAccountFakeBroker(),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            accounts = supervisor.authorized_accounts()
        self.assertEqual(len(accounts), 2)
        self.assertEqual(accounts[0]["currency"], "SGD")
        self.assertEqual(accounts[0]["balance"], "100000.00")
        self.assertEqual(accounts[0]["nav"], "100000.00")
        self.assertEqual(accounts[1]["currency"], "USD")
        self.assertEqual(accounts[1]["balance"], "100000.00")
        self.assertEqual(accounts[1]["nav"], "100000.00")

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

    def test_instance_lock_can_be_reacquired_after_close(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "console.lock"
            first = _InstanceLock(path)
            first.acquire()
            first.close()
            second = _InstanceLock(path)
            second.acquire()
            try:
                self.assertEqual(path.read_text(encoding="utf-8"), str(os.getpid()))
            finally:
                second.close()

    def test_failed_startup_releases_instance_lock_for_supervised_restart(self) -> None:
        import quantbrain.services.control_console as console_module

        with tempfile.TemporaryDirectory() as directory:
            environment = {"QB_RUNTIME_DIR": directory, "QB_LOG_DIR": directory, "OANDA_ENVIRONMENT": "practice"}
            with patch.dict(os.environ, environment), patch.object(
                console_module, "build_application", side_effect=KeyError("damaged state")
            ):
                self.assertEqual(console_module.main(["--host", "127.0.0.1", "--port", "0"]), 2)
            lock = _InstanceLock(Path(directory) / "control_console.lock")
            lock.acquire()
            lock.close()

    def test_requests_with_non_loopback_host_are_refused(self) -> None:
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        from types import SimpleNamespace

        stub = SimpleNamespace(
            html=lambda: b"<html>console</html>",
            token="test-token",
            supervisor=SimpleNamespace(public_status=lambda: {"ok": True}),
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(stub))  # type: ignore[arg-type]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]

        def request(method: str, path: str, host: str) -> int:
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            connection.putrequest(method, path, skip_host=True)
            connection.putheader("Host", host)
            if method != "GET":
                connection.putheader("Content-Type", "application/json")
                connection.putheader("Content-Length", "2")
                connection.putheader("X-QuantBrain-Control-Token", "test-token")
            connection.endheaders(b"{}" if method != "GET" else None)
            status = connection.getresponse().status
            connection.close()
            return status

        try:
            for host in (f"127.0.0.1:{port}", f"localhost:{port}", "localhost:9766", f"[::1]:{port}"):
                self.assertEqual(request("GET", "/api/status", host), HTTPStatus.OK, host)
            for host in ("evil.example:8766", "attacker.test", "", "127.0.0.1.evil.example"):
                self.assertEqual(request("GET", "/", host), HTTPStatus.FORBIDDEN, host)
                self.assertEqual(request("PATCH", "/api/execution", host), HTTPStatus.FORBIDDEN, host)
                self.assertEqual(request("POST", "/api/run/rule_based", host), HTTPStatus.FORBIDDEN, host)
        finally:
            server.shutdown()
            server.server_close()

    def test_identity_endpoint_does_not_build_full_broker_status(self) -> None:
        supervisor = MagicMock()
        supervisor.instance_id = "demo"
        supervisor.environment = "practice"
        application = MagicMock()
        application.supervisor = supervisor
        handler = make_handler(application)
        with patch.object(handler, "_host_allowed", return_value=True), patch.object(
            handler, "_json"
        ) as send_json:
            instance = object.__new__(handler)
            instance.path = "/api/identity"
            instance.do_GET()
        send_json.assert_called_once_with(
            HTTPStatus.OK,
            {
                "instance": {
                    "instance_id": "demo",
                    "environment": "practice",
                    "live": False,
                }
            },
        )
        supervisor.public_status.assert_not_called()

    def test_response_to_disconnected_browser_is_dropped_quietly(self) -> None:
        class ClosedSocket:
            def write(self, data: bytes) -> None:
                raise BrokenPipeError(32, "Broken pipe")

        handler_class = make_handler(object())  # type: ignore[arg-type]
        handler = handler_class.__new__(handler_class)
        handler.wfile = ClosedSocket()
        handler.request_version = "HTTP/1.1"
        handler.requestline = "GET /api/status HTTP/1.1"
        handler.command = "GET"
        handler.close_connection = False
        handler._json(HTTPStatus.OK, {"ok": True})
        self.assertTrue(handler.close_connection)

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
        self.assertTrue(
            'id="open-settings"' in source or ">Settings</button>" in source
        )
        self.assertTrue(
            'id="open-strategies"' in source or ">Strategies</button>" in source
        )
        self.assertTrue(
            'settingsDialog.showModal()' in source or 'data-tab="settings"' in source
        )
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

    def test_closed_trade_report_maps_outcome_and_is_cached(self) -> None:
        broker = FakeBroker(False)
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            account = broker.config.account_id
            report = supervisor.closed_trade_report([account])
            supervisor.closed_trade_report([account])
            self.assertEqual(broker.closed_trade_requests, 1)
            self.assertNotIn("closed_trades", supervisor.public_status())
        history = report["accounts"][0]["trades"]
        managed = next(t for t in history if t["trade_id"] == "11")
        manual = next(t for t in history if t["trade_id"] == "5")
        self.assertEqual(managed["side"], "SELL")
        self.assertEqual(managed["units"], 1000.0)
        self.assertEqual(managed["close_price"], "1.13896")
        self.assertEqual(managed["close_reason"], "Stop loss")
        self.assertEqual(managed["profile"], 2)
        self.assertEqual(manual["side"], "BUY")
        self.assertEqual(manual["close_reason"], "Closed")
        self.assertFalse(manual["managed"])
        summary = report["accounts"][0]["summary"]
        self.assertEqual(summary["trade_count"], 2)
        self.assertEqual(summary["wins"], 1)
        self.assertAlmostEqual(summary["realized_pl"], 7.9573)
        self.assertAlmostEqual(summary["net_pl"], 7.9866)

    def test_closed_trade_report_reads_subaccounts_without_switching_trading(self) -> None:
        class ReportBroker(MultiAccountFakeBroker):
            def get_closed_trades(self, count=50):
                suffix = self.config.account_id.rsplit("-", 1)[-1]
                self.read_while_orders_allowed = self.config.allow_order_submission
                profit = "7.50" if suffix == "001" else "-2.25"
                return [{"id": suffix, "instrument": "EUR_USD", "initialUnits": "-1000",
                         "realizedPL": profit, "financing": "0.10"}]

        broker = ReportBroker()
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            trading_config = broker.config
            report = supervisor.closed_trade_report(
                ["001-999-1234567-001", "001-999-1234567-002"]
            )
            self.assertEqual(broker.config, trading_config)
            self.assertFalse(broker.read_while_orders_allowed)
            with self.assertRaises(ValueError):
                supervisor.closed_trade_report(["001-999-9999999-001"])
            with self.assertRaises(ValueError):
                supervisor.closed_trade_report([])
        by_account = {item["account_id"]: item for item in report["accounts"]}
        self.assertEqual(by_account["001-999-1234567-001"]["currency"], "SGD")
        self.assertEqual(by_account["001-999-1234567-002"]["summary"]["realized_pl"], -2.25)
        totals = {item["currency"]: item for item in report["totals"]}
        self.assertEqual(set(totals), {"SGD", "USD"})
        self.assertEqual(totals["SGD"]["net_pl"], 7.6)

    def test_audited_trade_is_tagged_and_excluded_from_reports_and_drift(self) -> None:
        import json as _json

        broker = FakeBroker(False)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exclusions = root / "exclusions.json"
            exclusions.write_text(_json.dumps({
                "schema_version": 1,
                "exclusions": [{
                    "account_key": _account_key("practice", broker.config.account_id),
                    "trade_id": "11",
                    "classification": "intrabar_only_signal",
                    "reason": "No completed-candle signal.",
                }],
            }))
            reference = root / "reference.json"
            reference.write_text(_json.dumps({
                "schema_version": 1,
                "references": {"EUR_USD": {"net_r": [2.0, -1.0, -1.0, 2.0, -1.0] * 40}},
            }))
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(root / "control.json"),
                RuleBasedOandaSettings(state_path=root / "rule.json"),
                OandaH3ShadowSettings(state_path=root / "shadow.json"),
                performance_exclusions_path=exclusions,
                drift_reference_path=reference,
            )
            report = supervisor.closed_trade_report([broker.config.account_id])
            drift = supervisor.refresh_drift()

        excluded = next(item for item in report["accounts"][0]["trades"] if item["trade_id"] == "11")
        self.assertTrue(excluded["excluded_from_performance"])
        self.assertEqual(excluded["exclusion_classification"], "intrabar_only_signal")
        self.assertEqual(report["accounts"][0]["summary"]["raw_trade_count"], 2)
        self.assertEqual(report["accounts"][0]["summary"]["excluded_trade_count"], 1)
        self.assertEqual(report["accounts"][0]["summary"]["trade_count"], 1)
        self.assertAlmostEqual(report["accounts"][0]["summary"]["net_pl"], -0.0001)
        self.assertEqual(drift["excluded_trade_count"], 1)
        self.assertEqual(drift["samples"], [])
        self.assertEqual(broker.transaction_requests, 0)

    def test_closed_trade_report_converts_into_a_selected_account_currency(self) -> None:
        from quantbrain.domain import Quote

        class ConvertingBroker(MultiAccountFakeBroker):
            def get_closed_trades(self, count=50):
                suffix = self.config.account_id.rsplit("-", 1)[-1]
                profit = "7.50" if suffix == "001" else "-2.00"
                return [{"id": suffix, "instrument": "EUR_USD", "initialUnits": "-1000",
                         "realizedPL": profit, "financing": "0.00"}]

            def get_quote(self, instrument):
                if instrument != "USD_SGD":
                    raise ValueError(f"unknown instrument {instrument}")
                return Quote(instrument, "now", 1.2890, 1.2892)

        accounts = ["001-999-1234567-001", "001-999-1234567-002"]
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                ConvertingBroker(),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            in_sgd = supervisor.closed_trade_report(accounts, reporting_currency="SGD")
            in_usd = supervisor.closed_trade_report(accounts, reporting_currency="USD")
            with self.assertRaises(ValueError):
                supervisor.closed_trade_report(accounts, reporting_currency="EUR")
            unconverted = supervisor.closed_trade_report(accounts)
        sgd = in_sgd["reporting"]
        self.assertEqual(sgd["currency"], "SGD")
        self.assertAlmostEqual(sgd["rates"]["USD"], 1.2891)
        self.assertAlmostEqual(sgd["summary"]["net_pl"], 7.50 - 2.00 * 1.2891, places=4)
        self.assertEqual(sgd["summary"]["trade_count"], 2)
        usd_account = next(a for a in in_sgd["accounts"] if a["currency"] == "USD")
        self.assertAlmostEqual(usd_account["trades"][0]["realized_pl_reporting"], -2.5782)
        self.assertAlmostEqual(
            in_usd["reporting"]["summary"]["net_pl"], 7.50 / 1.2891 - 2.00, places=4
        )
        self.assertNotIn("reporting", unconverted)

    def test_drift_monitor_samples_managed_trades_in_r_and_caches_them(self) -> None:
        import json as _json

        broker = FakeBroker(False)
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "reference.json"
            reference.write_text(_json.dumps({
                "schema_version": 1,
                "references": {"EUR_USD": {"net_r": [2.0, -1.0, -1.0, 2.0, -1.0] * 40}},
            }))
            samples_path = Path(directory) / "samples.json"
            supervisor = PracticeStrategySupervisor(
                broker,  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
                drift_reference_path=reference,
                drift_samples_path=samples_path,
            )
            self.assertEqual(supervisor.drift_summary()["status"], "PENDING")
            trading_config = broker.config
            result = supervisor.refresh_drift()
            self.assertEqual(broker.config, trading_config)
            self.assertEqual(broker.transaction_requests, 2)
            supervisor.refresh_drift()
            self.assertEqual(broker.transaction_requests, 2)
            self.assertIn("11", samples_path.read_text())
            self.assertEqual(supervisor.public_status()["drift"]["status"], "OK")
        self.assertTrue(result["enabled"])
        self.assertEqual([sample["trade_id"] for sample in result["samples"]], ["11"])
        self.assertAlmostEqual(result["samples"][0]["r"], 2.3346, places=4)
        self.assertEqual(result["units"][0]["key"], "EUR_USD")
        self.assertEqual(result["units"][0]["trades"], 1)

    def test_drift_monitor_reports_when_reference_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
                drift_reference_path=Path(directory) / "missing.json",
            )
            result = supervisor.refresh_drift()
        self.assertFalse(result["enabled"])
        self.assertIn("drift reference unavailable", result["error"])

    def test_drift_status_change_is_recorded_in_activity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            unit = {"key": "EUR_USD", "label": "EUR/USD", "trades": 60, "status": "DRIFT",
                    "tests": [{"name": "Edge decay (CUSUM)", "status": "DRIFT"}]}
            supervisor._record_drift_changes({"units": [unit]})
            supervisor._record_drift_changes({"units": [unit]})
            activity = [item for item in supervisor.public_status()["activity"] if item["source"] == "strategy_drift"]
        self.assertEqual(len(activity), 1)
        self.assertEqual(activity[0]["level"], "WARNING")
        self.assertIn("Strategy drift DRIFT on EUR/USD", activity[0]["message"])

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

    def test_public_status_timestamps_the_open_position_broker_check(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            supervisor = PracticeStrategySupervisor(
                FakeBroker(False),  # type: ignore[arg-type]
                FakeBroker(False),  # type: ignore[arg-type]
                StrategyControlStore(Path(directory) / "control.json"),
                RuleBasedOandaSettings(state_path=Path(directory) / "rule.json"),
                OandaH3ShadowSettings(state_path=Path(directory) / "shadow.json"),
            )
            status = supervisor.public_status()
        self.assertIn("open_positions_checked_at", status)
        self.assertEqual(datetime.fromisoformat(status["open_positions_checked_at"]).tzinfo, timezone.utc)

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
        self.assertIn("if (statusRefreshInFlight) return", source)
        self.assertIn("Broker checked", source)


if __name__ == "__main__":
    unittest.main()
