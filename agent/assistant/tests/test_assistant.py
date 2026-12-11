from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent.assistant.agent import Assistant, unsupported_numbers
from agent.assistant.console_tools import ConsoleTools, run_tool
from agent.assistant.telegram_bot import TelegramAssistant

STATUS = {
    "instance": {"environment": "live"},
    "account": {"connected": True, "account_id": "001-003-12345678-001", "name": "Primary SGD",
                "currency": "SGD", "balance": "1000.0",
                "nav": "1001.5", "unrealized_pl": "1.5", "open_trade_count": 1, "pending_order_count": 0},
    "accounts": {
        "selected_rule_account_id": "001-003-12345678-001",
        "rule_based": [
            {"account_id": "001-003-12345678-001", "masked_account_id": "••••8001", "name": "Primary SGD",
             "currency": "SGD", "balance": "1000.0", "nav": "1001.5", "unrealized_pl": "1.5",
             "open_trade_count": 1, "pending_order_count": 0, "available": True},
            {"account_id": "001-003-12345678-002", "masked_account_id": "••••8002", "name": "Secondary USD",
             "currency": "USD", "balance": "50000.0", "nav": "50000.0", "unrealized_pl": "0.0",
             "open_trade_count": 0, "pending_order_count": 0, "available": True},
        ],
    },
    "safety": {"entry_execution_enabled": False, "live_trading_allowed": True, "maximum_order_units": 1000},
    "workers": {"rule_based": {"state": "HEALTHY", "last_error": None}},
    "open_positions": [{"trade_id": "77", "instrument": "EUR_USD", "side": "SELL", "units": 1000.0,
                        "entry_price": "1.13230", "stop_loss": 1.1367, "take_profit": 1.11946, "profile": 2}],
    "activity": [{"timestamp": "t1", "source": "rule_based", "level": "INFO", "message": "Rule cycle complete — ok"},
                 {"timestamp": "t2", "source": "rule_based", "level": "ERROR", "message": "Cycle failed on 001-003-12345678-001"}],
    "drift": {"status": "OK"}, "performance_monitor": {"healthy": True},
}


def fake_fetch(url):
    if "/api/status" in url:
        return STATUS
    if "/api/reports/closed_trades" in url:
        return {
            "totals": [{"currency": "SGD", "net_pl": 12.5, "trade_count": 1}],
            "accounts": [
                {
                    "name": "Primary SGD",
                    "masked_account_id": "••••8001",
                    "trades": [{
                        "trade_id": "101", "instrument": "EUR_USD", "side": "BUY", "units": 1000.0,
                        "entry_price": "1.0850", "close_price": "1.0875", "open_time": "2026-10-01T10:00:00Z",
                        "close_time": "2026-10-01T12:00:00Z", "realized_pl": 25.0, "financing": -1.2,
                        "close_reason": "Take profit", "profile": 1,
                    }]
                },
                {
                    "name": "Secondary USD",
                    "masked_account_id": "••••8002",
                    "trades": [{
                        "trade_id": "102", "instrument": "USD_JPY", "side": "SELL", "units": 2000.0,
                        "entry_price": "150.20", "close_price": "150.00", "open_time": "2026-10-02T10:00:00Z",
                        "close_time": "2026-10-02T14:00:00Z", "realized_pl": 40.0, "financing": 0.0,
                        "close_reason": "Closed", "profile": 2,
                    }]
                }
            ]
        }
    raise OSError("down")


class ToolTests(unittest.TestCase):
    def test_account_ids_never_reach_the_model(self) -> None:
        tools = ConsoleTools({"live": "http://127.0.0.1:8766"}, fetch=fake_fetch)
        text = json.dumps([tools.overview("live"), tools.subaccounts("live"), tools.recent_activity("live", only_problems=True)])
        self.assertNotIn("12345678", text)
        self.assertIn("[account]", text)

    def test_subaccounts_tool_returns_all_subaccounts(self) -> None:
        tools = ConsoleTools({"live": "http://127.0.0.1:8766"}, fetch=fake_fetch)
        res = tools.subaccounts("live")["live"]
        self.assertEqual(len(res), 2)
        primary = next(a for a in res if a["name"] == "Primary SGD")
        secondary = next(a for a in res if a["name"] == "Secondary USD")
        self.assertTrue(primary["is_active_trading_account"])
        self.assertEqual(primary["balance"], "1000.0")
        self.assertFalse(secondary["is_active_trading_account"])
        self.assertEqual(secondary["balance"], "50000.0")

    def test_overview_includes_subaccounts_data(self) -> None:
        tools = ConsoleTools({"live": "http://127.0.0.1:8766"}, fetch=fake_fetch)
        overview = tools.overview("live")["live"]
        self.assertEqual(overview["subaccount_count"], 2)
        self.assertEqual(len(overview["subaccounts"]), 2)

    def test_closed_trades_aggregates_across_subaccounts(self) -> None:
        tools = ConsoleTools({"live": "http://127.0.0.1:8766"}, fetch=fake_fetch)
        report = tools.closed_trades("live", count=10)["live"]
        trades = report["trades"]
        self.assertEqual(len(trades), 2)
        self.assertEqual(report["open_trade_count"], 1)
        account_names = {t["account_name"] for t in trades}
        self.assertEqual(account_names, {"Primary SGD", "Secondary USD"})

    def test_open_positions_includes_masked_account_id(self) -> None:
        tools = ConsoleTools({"live": "http://127.0.0.1:8766"}, fetch=fake_fetch)
        positions = tools.open_positions("live")["live"]
        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]["account_name"], "Primary SGD")
        self.assertEqual(positions[0]["masked_account_id"], "••••8001")

    def test_routine_messages_filtered_and_unknown_tools_refused(self) -> None:
        tools = ConsoleTools({"live": "http://127.0.0.1:8766"}, fetch=fake_fetch)
        self.assertEqual(len(tools.recent_activity("live")["live"]), 1)
        self.assertIn("error", run_tool(tools, "close_trade", {"trade_id": "77"}))
        self.assertIn("error", run_tool(tools, "overview", {"instance": "paper"}))

    def test_unreachable_console_is_reported_not_invented(self) -> None:
        tools = ConsoleTools({"live": "http://127.0.0.1:8766"}, fetch=fake_fetch)
        self.assertFalse(tools.drift("live")["live"]["available"])


class FakeModel:
    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    def generate(self, contents, *, system, tools=()):
        self.seen.append(list(contents))
        return self.replies.pop(0)


class AgentTests(unittest.TestCase):
    def _assistant(self, replies):
        return Assistant(model=FakeModel(replies), tools=ConsoleTools({"live": "x"}, fetch=fake_fetch))

    def test_tool_call_then_grounded_answer(self) -> None:
        assistant = self._assistant([
            {"role": "model", "parts": [{"functionCall": {"name": "open_positions", "args": {"instance": "live"}}}]},
            {"role": "model", "parts": [{"text": "LIVE: EUR/USD SELL 1000 units, SL 1.1367, TP 1.11946."}]},
        ])
        self.assertEqual(assistant.answer("open positions on live?"), "LIVE: EUR/USD SELL 1000 units, SL 1.1367, TP 1.11946.")

    def test_invented_number_is_corrected_or_flagged(self) -> None:
        assistant = self._assistant([
            {"role": "model", "parts": [{"functionCall": {"name": "overview", "args": {"instance": "live"}}}]},
            {"role": "model", "parts": [{"text": "LIVE balance 1000.0 SGD, profit 250.75 SGD."}]},
            {"role": "model", "parts": [{"text": "LIVE balance 1000.0 SGD, profit 250.75 SGD."}]},
        ])
        answer = assistant.answer("how is live?")
        self.assertIn("Not verified against console data: 250.75", answer)

    def test_number_check_accepts_rounding_and_question_numbers(self) -> None:
        evidence = [{"nav": "1001.5", "pl": -44.0, "units": 1000.0, "time": "2026-10-02T06:04:22Z"}]
        self.assertEqual(unsupported_numbers("NAV 1,001.50, 1,000 units, P/L -44.00, on 2026-10-02", evidence), [])
        self.assertEqual(unsupported_numbers("last 100 trades", [], question="show last 100 trades"), [])

    def test_no_tool_reply_triggers_live_tool_nudge(self) -> None:
        assistant = self._assistant([
            {"role": "model", "parts": [{"text": "I cannot see any open positions."}]},
            {"role": "model", "parts": [{"functionCall": {"name": "open_positions", "args": {"instance": "live"}}}]},
            {"role": "model", "parts": [{"text": "LIVE: EUR/USD SELL 1,000 units."}]},
        ])
        self.assertEqual(assistant.answer("any open trade?"), "LIVE: EUR/USD SELL 1,000 units.")
        self.assertEqual(len(assistant.model.seen), 3)

    def test_expired_history_is_cleared_before_next_question(self) -> None:
        now = [0.0]
        model = FakeModel([
            {"role": "model", "parts": [{"functionCall": {"name": "open_positions", "args": {"instance": "live"}}}]},
            {"role": "model", "parts": [{"text": "LIVE: 1 open trade."}]},
            {"role": "model", "parts": [{"functionCall": {"name": "open_positions", "args": {"instance": "live"}}}]},
            {"role": "model", "parts": [{"text": "LIVE: 1 open trade."}]},
        ])
        assistant = Assistant(model=model, tools=ConsoleTools({"live": "x"}, fetch=fake_fetch),
                              history_ttl_seconds=60.0, monotonic=lambda: now[0])
        assistant.answer("open trades?")
        now[0] = 120.0
        assistant.answer("open trades?")
        # The second turn's first model call should have only the fresh user prompt (no stale history).
        self.assertEqual(len(model.seen[2]), 1)


class TelegramTests(unittest.TestCase):
    def test_only_the_operator_chat_is_answered(self) -> None:
        sent = []

        def api(token, method, params, timeout=40.0):
            if method == "sendMessage":
                sent.append((params["chat_id"], params["text"]))
            return {"ok": True}

        with tempfile.TemporaryDirectory() as directory:
            bot = TelegramAssistant(token="t", allowed_chat_id="42", answer=lambda q, c: f"answer to {q}",
                                    reset=lambda c: None, state_path=Path(directory) / "offset.json", api=api)
            now = int(datetime.now(timezone.utc).timestamp())
            bot.handle({"message": {"chat": {"id": 999}, "date": now, "text": "show balance"}})
            bot.handle({"message": {"chat": {"id": 42}, "date": now, "text": "show balance"}})
            bot.handle({"message": {"chat": {"id": 42}, "date": now - 3600, "text": "old message"}})
        self.assertEqual(sent, [("42", "answer to show balance")])


if __name__ == "__main__":
    unittest.main()
