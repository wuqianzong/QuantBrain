from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.llm.gemini_pool import GeminiPool, PoolExhausted, key_fingerprint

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

    def test_two_agents_share_one_quota_record(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "pool.json"
            first_transport = Transport(lambda model, key: (429, DAILY) if key == "k1" else (200, OK))
            first = GeminiPool(keys=["k1", "k2"], models=["m1"], state_path=state, transport=first_transport)
            second_transport = Transport(lambda model, key: (200, OK))
            second = GeminiPool(keys=["k2", "k1"], models=["m1"], state_path=state, transport=second_transport)
            first.generate([], system="s")                     # k1 is used up by the first agent
            second.generate([], system="s")
            second.generate([], system="s")
            self.assertNotIn(("m1", "k1"), second_transport.calls)   # different key order, same record

    def test_keys_never_written_to_the_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "pool.json"
            secret = "AIzaSy-very-secret-key"
            pool = GeminiPool(keys=[secret, "k2"], models=["m1"], state_path=state,
                              transport=Transport(lambda model, key: (429, DAILY) if key == secret else (200, OK)))
            pool.generate([], system="s")
            text = state.read_text()
            self.assertNotIn(secret, text)
            self.assertIn(key_fingerprint(secret), text)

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


if __name__ == "__main__":
    unittest.main()
