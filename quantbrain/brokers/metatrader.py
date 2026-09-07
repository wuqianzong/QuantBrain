"""Compatibility adapter for packets produced by the existing MQL5 EA.

MetaTrader remains responsible for its market data and execution in this path.
The adapter intentionally preserves the existing request/response contract.
"""

from __future__ import annotations

from typing import Any, Mapping, Protocol


class InferenceProcessor(Protocol):
    def process_request(self, json_request: Mapping[str, Any]) -> Mapping[str, Any]: ...


class MetaTraderBridgeAdapter:
    name = "metatrader"

    def __init__(self, inference_engine: InferenceProcessor) -> None:
        self.inference_engine = inference_engine

    def process_packet(self, packet: Mapping[str, Any]) -> Mapping[str, Any]:
        header = packet.get("header")
        payload = packet.get("payload")
        if not isinstance(header, Mapping) or not isinstance(payload, Mapping):
            return {"status": "ERROR", "error": "header and payload are required"}
        if header.get("request_type") != "PREDICT":
            return {"status": "ERROR", "error": "unsupported request_type"}
        if not header.get("strategy_id"):
            return {"status": "ERROR", "error": "strategy_id is required"}
        if not isinstance(payload.get("contexts"), list):
            return {"status": "ERROR", "error": "payload.contexts must be a list"}
        return self.inference_engine.process_request(packet)
