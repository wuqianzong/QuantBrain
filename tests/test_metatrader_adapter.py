from __future__ import annotations

import unittest

from quantbrain.brokers.metatrader import MetaTraderBridgeAdapter


class FakeInferenceEngine:
    def process_request(self, request):
        return {"status": "OK", "same_object": request is self.request}


class MetaTraderAdapterTests(unittest.TestCase):
    def test_preserves_valid_packet(self) -> None:
        engine = FakeInferenceEngine()
        packet = {
            "header": {"request_type": "PREDICT", "strategy_id": "existing"},
            "payload": {"contexts": []},
        }
        engine.request = packet
        result = MetaTraderBridgeAdapter(engine).process_packet(packet)
        self.assertEqual(result, {"status": "OK", "same_object": True})

    def test_rejects_invalid_packet_without_calling_inference(self) -> None:
        engine = FakeInferenceEngine()
        result = MetaTraderBridgeAdapter(engine).process_packet({})
        self.assertEqual(result["status"], "ERROR")


if __name__ == "__main__":
    unittest.main()
