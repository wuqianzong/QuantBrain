"""Shared LLM access for QuantBrain agents.

    from agent.llm import shared_pool, ask

    pool = shared_pool()                       # ChatModel with function calling
    text = ask("Summarise this", system="...") # plain text, no tools

Every agent on the machine uses the same free Gemini key pool and the same
quota record, so they never retry keys another agent has used up.

Configuration (environment variables, all optional):
    QB_LLM_GEMINI_KEYS_FILE  one API key per line   (default agent/llm/.gemini_keys)
    QB_LLM_GEMINI_MODELS     comma list, tried in order
                             (default gemini-3.5-flash-lite,gemini-3.1-flash-lite)
    QB_LLM_STATE_FILE        shared quota record   (default agent/llm/state/gemini_pool.json)
An agent that needs a different model order passes ``models=`` instead.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Sequence

from agent.llm.gemini_pool import ChatModel, GeminiPool, ModelCallFailed, PoolExhausted, key_fingerprint

__all__ = ["ChatModel", "GeminiPool", "ModelCallFailed", "PoolExhausted", "ask", "default_models",
           "key_fingerprint", "shared_pool"]

HERE = Path(__file__).resolve().parent
DEFAULT_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
_pools: dict[tuple[str, ...], GeminiPool] = {}
_pools_lock = threading.Lock()


def default_models() -> tuple[str, ...]:
    configured = [m.strip() for m in os.getenv("QB_LLM_GEMINI_MODELS", "").split(",") if m.strip()]
    return tuple(configured) or DEFAULT_MODELS


def shared_pool(models: Sequence[str] | None = None) -> GeminiPool:
    """The process-wide pool for this model order (created on first use)."""
    order = tuple(models or default_models())
    with _pools_lock:
        if order not in _pools:
            keys = Path(os.getenv("QB_LLM_GEMINI_KEYS_FILE", str(HERE / ".gemini_keys")))
            if not keys.is_file():
                raise FileNotFoundError(f"Gemini key file not found: {keys} (one API key per line)")
            state = Path(os.getenv("QB_LLM_STATE_FILE", str(HERE / "state" / "gemini_pool.json")))
            _pools[order] = GeminiPool.from_key_file(keys, models=order, state_path=state)
        return _pools[order]


def ask(prompt: str, *, system: str = "You are a helpful assistant.", models: Sequence[str] | None = None) -> str:
    """One plain-text question and answer through the shared pool."""
    reply = shared_pool(models).generate([{"role": "user", "parts": [{"text": prompt}]}], system=system)
    return "".join(part.get("text", "") for part in reply.get("parts", []) if not part.get("thought"))
