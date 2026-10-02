from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent.assistant.agent import Assistant, unsupported_numbers
from agent.assistant.console_tools import ConsoleTools, run_tool
from agent.assistant.llm_pool import GeminiPool, PoolExhausted
from agent.assistant.telegram_bot import TelegramAssistant

OK = json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": "hi"}]}}]}).encode()
DAILY = json.dumps({"error": {"code": 429, "message": "Quota exceeded for metric generate_content_free_tier_requests, limit: GenerateRequestsPerDayPerProjectPerModel"}}).encode()
MINUTE = json.dumps({"error": {"code": 429, "message": "Quota exceeded: GenerateRequestsPerMinutePerProjectPerModel"}}).encode()


class Transport:
    def __init__(self, script):
        self.script, self.calls = script, []

    def __call__(self, url, body, headers, timeout):
        model = url.rsplit("/", 1)[1].split(":")[0]
        key = headers["x-goog-api-key"]
        self.calls.append((model, key))
        return self.script(model, key)


class PoolTests(unittest.TestCase):
    def test_rotates_keys_then_models_and_remembers_daily_exhaustion(self) -> None:
        def script(model, key):
            return (200, OK) if (model, key) == ("m2", "k1") else (429, DAILY)

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "pool.json"
            transport = Transport(script)
            pool = GeminiPool(keys=["k1", "k2"], models=["m1", "m2"], state_path=state, transport=transport)
            self.assertEqual(pool.generate([], system="s")["parts"][0]["text"], "hi")
            self.assertEqual(transport.calls, [("m1", "k1"), ("m1", "k2"), ("m2", "k1")])
            again = GeminiPool(keys=["k1", "k2"], models=["m1", "m2"], state_path=state, transport=transport)
            self.assertEqual(again.remaining(), {"m1": 0, "m2": 2})

    def test_per_minute_limit_only_cools_the_key_down(self) -> None:
        now = [0.0]
        transport = Transport(lambda model, key: (429, MINUTE) if key == "k1" else (200, OK))
        pool = GeminiPool(keys=["k1", "k2"], models=["m1"], transport=transport, monotonic=lambda: now[0])
        pool.generate([], system="s")
        self.assertEqual(pool.remaining(), {"m1": 2})          # not marked exhausted for the day
        pool.generate([], system="s")
        self.assertEqual(transport.calls[-1], ("m1", "k2"))      # k1 still cooling down
        now[0] = 70.0
        pool.generate([], system="s")
        self.assertEqual(transport.calls[-2], ("m1", "k1"))      # k1 tried again after the cooldown

    def test_all_exhausted_raises(self) -> None:
        pool = GeminiPool(keys=["k1"], models=["m1"], transport=Transport(lambda m, k: (429, DAILY)))
        with self.assertRaises(PoolExhausted):
            pool.generate([], system="s")


STATUS = {
    "instance": {"environment": "live"},
    "account": {"connected": True, "account_id": "001-003-12345678-001", "currency": "SGD", "balance": "1000.0",
                "nav": "1001.5", "unrealized_pl": "1.5", "open_trade_count": 1, "pending_order_count": 0},
    "accounts": {"selected_rule_account_id": "001-003-12345678-001"},
    "safety": {"entry_execution_enabled": False, "live_trading_allowed": True, "maximum_order_units": 1000},
    "workers": {"rule_based": {"state": "HEALTHY", "last_error": None}},
    "open_positions": [{"trade_id": "77", "instrument": "EUR_USD", "side": "SELL", "units": 1000.0,
                        "entry_price": "1.13230", "stop_loss": 1.1367, "take_profit": 1.11946, "profile": 2}],
    "activity": [{"timestamp": "t1", "source": "rule_based", "level": "INFO", "message": "Rule cycle complete — ok"},
                 {"timestamp": "t2", "source": "rule_based", "level": "ERROR", "message": "Cycle failed on 001-003-12345678-001"}],
    "drift": {"status": "OK"}, "performance_monitor": {"healthy": True},
}


def fake_fetch(url):
    if url.endswith("/api/status"):
        return STATUS
    raise OSError("down")


class ToolTests(unittest.TestCase):
    def test_account_ids_never_reach_the_model(self) -> None:
        tools = ConsoleTools({"live": "http://127.0.0.1:8766"}, fetch=fake_fetch)
        text = json.dumps([tools.overview("live"), tools.recent_activity("live", only_problems=True)])
        self.assertNotIn("12345678", text)
        self.assertIn("[account]", text)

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
        evidence = [{"nav": "1001.5", "pl": -44.0, "time": "2026-10-02T06:04:22Z"}]
        self.assertEqual(unsupported_numbers("NAV 1,001.50, P/L -44.00, on 2026-10-02", evidence), [])
        self.assertEqual(unsupported_numbers("last 100 trades", [], question="show last 100 trades"), [])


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
