from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from quantbrain.notifications import Notifier, notifier_from_environment, transaction_notifications
from quantbrain.performance import OandaPerformanceMonitor
from quantbrain.services.control_console import PracticeStrategySupervisor
from test_performance import PerformanceBroker


class Recorder:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, str, str, str]] = []
        self.fail = fail

    def __call__(self, note, prefix) -> None:
        if self.fail:
            raise ConnectionError("channel down")
        self.sent.append((prefix, note.category, note.title, note.body))


class RecordingNotifier:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def notify(self, *args, **kwargs) -> bool:
        self.calls.append((args, kwargs))
        return True


class NotifierTests(unittest.TestCase):
    def test_delivers_with_prefix_and_respects_categories(self) -> None:
        recorder = Recorder()
        notifier = Notifier(senders=[("fake", recorder)], prefix="[LIVE live]",
                            categories=frozenset({"transaction", "security"}))
        self.assertTrue(notifier.notify("transaction", "info", "Opened EUR/USD", "body"))
        self.assertFalse(notifier.notify("info", "info", "ignored"))
        self.assertTrue(notifier.flush())
        self.assertEqual(recorder.sent, [("[LIVE live]", "transaction", "Opened EUR/USD", "body")])

    def test_repeated_warning_is_suppressed_within_window(self) -> None:
        now = [0.0]
        recorder = Recorder()
        notifier = Notifier(senders=[("fake", recorder)], dedupe_seconds=1800, clock=lambda: now[0])
        self.assertTrue(notifier.notify("warning", "warning", "Cycle failed", dedupe_key="k"))
        now[0] = 600
        self.assertFalse(notifier.notify("warning", "warning", "Cycle failed", dedupe_key="k"))
        now[0] = 1900
        self.assertTrue(notifier.notify("warning", "warning", "Cycle failed", dedupe_key="k"))
        notifier.flush()
        self.assertEqual(len(recorder.sent), 2)

    def test_failing_channel_is_counted_and_never_raises(self) -> None:
        notifier = Notifier(senders=[("broken", Recorder(fail=True))])
        import quantbrain.notifications as module
        original = module.time.sleep
        module.time.sleep = lambda seconds: None
        try:
            self.assertTrue(notifier.notify("warning", "warning", "x"))
            self.assertTrue(notifier.flush())
        finally:
            module.time.sleep = original
        self.assertEqual(notifier.failed, 1)

    def test_no_channel_configured_sends_nothing(self) -> None:
        notifier = notifier_from_environment("demo", "practice", environ={})
        self.assertFalse(notifier.enabled)
        self.assertFalse(notifier.notify("transaction", "info", "x"))

    def test_environment_builds_telegram_channel_and_live_prefix(self) -> None:
        notifier = notifier_from_environment(
            "live", "live",
            environ={"QB_NOTIFY_TELEGRAM_BOT_TOKEN": "123:abc", "QB_NOTIFY_TELEGRAM_CHAT_ID": "42"},
        )
        self.assertEqual(notifier.channel_names, ["telegram"])
        self.assertEqual(notifier.prefix, "[LIVE live]")


class TransactionMessageTests(unittest.TestCase):
    def test_quantbrain_entry_is_a_transaction_message(self) -> None:
        record = {"transaction_type": "ORDER_FILL", "instrument": "EUR_USD", "profile": 2,
                  "client_order_id": "qb-rbt-p2-202610010200", "price": 1.1323,
                  "trade_opened": {"trade_id": "1127", "units": -1000, "price": 1.1323}}
        [(category, severity, title, body)] = transaction_notifications(record, "USD")
        self.assertEqual((category, severity), ("transaction", "info"))
        self.assertEqual(title, "Opened EUR/USD P2 SELL")
        self.assertIn("1000 units @ 1.1323", body)

    def test_entry_not_placed_by_quantbrain_is_a_security_alert(self) -> None:
        record = {"transaction_type": "ORDER_FILL", "instrument": "XAU_USD", "client_order_id": None,
                  "trade_opened": {"trade_id": "99", "units": 50, "price": 2400}}
        [(category, severity, title, _)] = transaction_notifications(record)
        self.assertEqual((category, severity), ("security", "critical"))
        self.assertEqual(title, "Trade opened NOT by QuantBrain")

    def test_stop_loss_close_reports_profit_and_loss(self) -> None:
        record = {"transaction_type": "ORDER_FILL", "instrument": "EUR_USD", "profile": 2,
                  "reason": "STOP_LOSS_ORDER", "price": 1.1367,
                  "trades_closed": [{"trade_id": "1127", "realized_pl": -44.0}]}
        [(category, _, title, body)] = transaction_notifications(record, "USD")
        self.assertEqual(category, "transaction")
        self.assertEqual(title, "Closed EUR/USD P2 -44.00 USD")
        self.assertIn("stop-loss hit", body)

    def test_rejects_transfers_and_margin_calls(self) -> None:
        self.assertEqual(transaction_notifications({"transaction_type": "MARKET_ORDER_REJECT"})[0][0], "warning")
        self.assertEqual(transaction_notifications({"transaction_type": "TRANSFER_FUNDS"})[0][0], "security")
        self.assertEqual(transaction_notifications({"transaction_type": "MARGIN_CALL_ENTER"})[0][1], "critical")
        self.assertEqual(transaction_notifications({"transaction_type": "DAILY_FINANCING"}), [])


class ConsoleIntegrationTests(unittest.TestCase):
    def _supervisor(self) -> SimpleNamespace:
        return SimpleNamespace(notifier=RecordingNotifier(),
                               _performance_monitor=SimpleNamespace(currency="USD"))

    def test_warnings_and_entry_switches_are_forwarded_but_routine_activity_is_not(self) -> None:
        fake = self._supervisor()
        PracticeStrategySupervisor._notify_activity(fake, "exit_management", "INFO", "stop updated", {})
        PracticeStrategySupervisor._notify_activity(fake, "rule_based", "ERROR", "Cycle failed: TimeoutError", {})
        PracticeStrategySupervisor._notify_activity(fake, "control", "WARNING", "Live new entries enabled", {"enabled": True})
        categories = [call[0][0] for call in fake.notifier.calls]
        self.assertEqual(categories, ["warning", "security"])
        self.assertEqual(fake.notifier.calls[1][0][2], "New entries ENABLED")

    def test_only_recent_transactions_are_notified(self) -> None:
        fake = self._supervisor()
        now = datetime.now(timezone.utc)
        fill = {"transaction_type": "ORDER_FILL", "instrument": "EUR_USD", "client_order_id": "qb-rbt-p1-1",
                "trade_opened": {"trade_id": "1", "units": 1000, "price": 1.1}}
        PracticeStrategySupervisor._notify_transaction(fake, {**fill, "transaction_time": (now - timedelta(days=30)).isoformat()})
        self.assertEqual(fake.notifier.calls, [])
        PracticeStrategySupervisor._notify_transaction(fake, {**fill, "transaction_time": now.isoformat()})
        self.assertEqual(len(fake.notifier.calls), 1)

    def test_performance_monitor_calls_hook_and_survives_its_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            monitor = OandaPerformanceMonitor(PerformanceBroker(), state_path=Path(directory) / "state.json")
            seen: list[str] = []

            def hook(record) -> None:
                seen.append(record["transaction_type"])
                raise RuntimeError("notifier broken")

            monitor.on_transaction = hook
            monitor.capture(force=True)
            monitor.capture(force=True)
        self.assertEqual(seen, ["ORDER_FILL"])
        self.assertEqual(monitor.currency, "USD")



class ActionMessageTests(unittest.TestCase):
    ENTRY = {"kind": "ENTRY", "instrument": "EUR_USD", "profile": 2, "side": "SELL", "order_type": "MARKET",
             "units": 1000, "signal_price": 1.1323, "stop_loss": 1.1367, "take_profit": 1.11946}

    def test_order_placed_blocked_and_signal_only(self) -> None:
        from quantbrain.notifications import action_notifications

        [(category, _, title, body)] = action_notifications({**self.ENTRY, "accepted": True})
        self.assertEqual((category, title), ("transaction", "Order placed EUR/USD P2 SELL MARKET"))
        self.assertIn("1000 units ~1.1323, SL 1.1367, TP 1.11946", body)
        self.assertEqual(action_notifications({**self.ENTRY, "dry_run": True,
                                               "execution_block_reason": "maximum_order_units_exceeded"})[0][0], "warning")
        self.assertIn("not placed", action_notifications({**self.ENTRY, "dry_run": True})[0][2])
        self.assertEqual(action_notifications({**self.ENTRY, "accepted": False})[0][2], "Order REJECTED EUR/USD P2 SELL")

    def test_stop_updates_are_throttled_but_state_changes_are_immediate(self) -> None:
        fake = SimpleNamespace(notifier=RecordingNotifier(), _exit_notified={})
        update = {"kind": "EXIT_REPLACE", "instrument": "EUR_USD", "trade_id": "1127", "reason": "Mmt1",
                  "stop_loss": 1.13609, "take_profit": 1.11946}
        notify = PracticeStrategySupervisor._notify_action
        notify(fake, update, now=0)                                              # first: sent
        notify(fake, {**update, "stop_loss": 1.13661}, now=60)                    # 1 min later: throttled
        notify(fake, {**update, "stop_loss": 1.1367}, now=1900)                   # after 30 min: sent
        notify(fake, {**update, "stop_loss": 1.1367, "reason": "Exit"}, now=1960) # state change: sent at once
        titles = [call[0][2] for call in fake.notifier.calls]
        bodies = [call[0][3] for call in fake.notifier.calls]
        self.assertEqual(len(titles), 3)
        self.assertEqual(titles[2], "SL/TP updated EUR/USD #1127 (Exit)")
        self.assertEqual(bodies[1], "SL 1.13609 -> 1.1367, TP 1.11946 (unchanged)")

    def test_closed_trade_forgets_its_stop_history(self) -> None:
        fake = SimpleNamespace(notifier=RecordingNotifier(), _exit_notified={"1127": {"sent_at": 0}},
                               _performance_monitor=SimpleNamespace(currency="USD"))
        PracticeStrategySupervisor._notify_transaction(
            fake, {"transaction_type": "ORDER_FILL", "transaction_time": datetime.now(timezone.utc).isoformat(),
                   "trades_closed": [{"trade_id": "1127", "realized_pl": 6.82}], "instrument": "EUR_USD"})
        self.assertEqual(fake._exit_notified, {})


if __name__ == "__main__":
    unittest.main()
