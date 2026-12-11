"""Answer questions about the QuantBrain consoles with read-only tool calls.

Flow per question: the model chooses tools (only the declared read-only
console tools can run), reads their results, and answers. Every number in the
answer must appear in the tool results; if one does not, the model is asked to
correct it once, and any figure still unsupported is flagged in the reply.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from agent.assistant.console_tools import TOOL_DECLARATIONS, ConsoleTools, run_tool
from agent.llm import ChatModel

SYSTEM_PROMPT = """You are the operator's assistant for QuantBrain, an automated FX trading system with two consoles: DEMO (practice/mock money) and LIVE (real money).

Rules:
- Answer only from fresh results of your tools called in this turn. Never guess, invent, or reuse old numbers, trades, or statuses from earlier conversation messages.
- Always call the relevant tool(s) in this turn for any question about accounts, subaccounts, open trades, closed trades, profit/P&L, balances, worker health, drift, or activity.
- Console instance names: use 'demo' for DEMO/practice/mock/paper, 'live' for LIVE/real, or 'all' for both. Never pass 'mock' or 'practice' as the instance argument.
- Tool guide:
  * open_positions: currently open/active trades, entry prices, stop-loss/take-profit, and unrealized P/L.
  * overview / subaccounts: account balances, NAV, open trade counts, all authorized subaccounts, worker health, and safety flags.
  * closed_trades: ONLY already-closed historical trades and realized P/L (not open trades).
  * recent_activity / drift / strategy_settings: console events/warnings, drift status, and pair/profile config.
- When asked generally about trades or current profit, check open_positions and overview (and closed_trades only if historical trades are relevant).
- Always say whether information is from DEMO or LIVE. Treat LIVE as the important one. Distinguish subaccounts by name or masked ID.
- You can only read. You cannot place, close or modify trades, or change any setting. If asked to, say you cannot and that the operator must use the console.
- If a console is not reachable, say so plainly.
- Be brief: this is a Telegram chat. Use short lines, no tables, no markdown headers. Give currency with amounts.
- Times in the data are UTC; say "UTC".
Current time: {now} UTC."""

MAX_TOOL_ROUNDS = 4
DEFAULT_HISTORY_TTL_SECONDS = 1800.0
_NUMBER = re.compile(
    r"(?<![\w.,])[-+]?\d[\d,]*\.\d+|(?<![\w.,])[-+]?(?:\d{1,3}(?:,\d{3})+|\d{3,})(?!(?:\d|\.\d))"
)
_CONVERSATIONAL_ONLY = re.compile(
    r"^\s*(?:hi|hello|hey|yo|good\s+(?:morning|afternoon|evening)|thanks|thank\s+you|thx|ok|okay|got\s+it|cool|bye)\W*$",
    re.IGNORECASE,
)


def _numbers(text: str) -> set[str]:
    found = set()
    for token in _NUMBER.findall(text):
        cleaned = token.replace(",", "").lstrip("+")
        try:
            value = float(cleaned)
        except ValueError:
            continue
        found.add(_canonical(value))
    return found


def _canonical(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _evidence_numbers(evidence: Sequence[Any]) -> set[str]:
    values: set[str] = set()

    def walk(item: Any) -> None:
        if isinstance(item, Mapping):
            for v in item.values():
                walk(v)
        elif isinstance(item, list):
            for v in item:
                walk(v)
        elif isinstance(item, bool) or item is None:
            return
        elif isinstance(item, (int, float)):
            for digits in (0, 1, 2, 3, 4, 5):
                values.add(_canonical(round(float(item), digits)))
            values.add(_canonical(abs(float(item))))
        elif isinstance(item, str):
            for token in _numbers(item):
                values.add(token)
                number = float(token)
                for digits in (0, 1, 2, 3, 4, 5):
                    values.add(_canonical(round(number, digits)))
                values.add(_canonical(abs(number)))
    walk(list(evidence))
    return values


def unsupported_numbers(answer: str, evidence: Sequence[Any], question: str = "") -> list[str]:
    """Numbers in the answer that appear neither in tool results nor in the question."""
    allowed = _evidence_numbers(evidence) | _numbers(question)
    return sorted(n for n in _numbers(answer) if n not in allowed and _canonical(abs(float(n))) not in allowed)


def _text_of(content: Mapping[str, Any]) -> str:
    return "".join(part.get("text", "") for part in content.get("parts", []) if not part.get("thought"))


def _needs_live_tools(question: str) -> bool:
    return not _CONVERSATIONAL_ONLY.match(question or "")


@dataclass
class Assistant:
    model: ChatModel
    tools: ConsoleTools
    history_turns: int = 6
    history_ttl_seconds: float = DEFAULT_HISTORY_TTL_SECONDS
    monotonic: Callable[[], float] = time.monotonic
    _history: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    _history_updated_at: dict[str, float] = field(default_factory=dict)

    def _run_tool_loop(
        self,
        contents: list[dict[str, Any]],
        *,
        system: str,
        evidence: list[Any],
    ) -> tuple[Mapping[str, Any], bool]:
        reply: Mapping[str, Any] = {}
        pending_calls = False
        for _ in range(MAX_TOOL_ROUNDS + 1):
            reply = self.model.generate(contents, system=system, tools=TOOL_DECLARATIONS)
            calls = [part["functionCall"] for part in reply.get("parts", []) if "functionCall" in part]
            if not calls:
                pending_calls = False
                break
            pending_calls = True
            contents.append(dict(reply))  # keep the model's parts verbatim (incl. thought signatures)
            responses = []
            for call in calls:
                result = run_tool(self.tools, call.get("name", ""), call.get("args") or {})
                evidence.append(result)
                responses.append({"functionResponse": {"name": call.get("name"), "response": {"result": result}}})
            contents.append({"role": "user", "parts": responses})
        return reply, pending_calls

    def answer(self, question: str, conversation: str = "default") -> str:
        now = self.monotonic()
        last_active = self._history_updated_at.get(conversation)
        if last_active is not None and (now - last_active) > self.history_ttl_seconds:
            self._history.pop(conversation, None)
        system = SYSTEM_PROMPT.format(now=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
        history = self._history.setdefault(conversation, [])
        contents: list[dict[str, Any]] = [*history, {"role": "user", "parts": [{"text": question}]}]
        evidence: list[Any] = []
        reply, pending_calls = self._run_tool_loop(contents, system=system, evidence=evidence)
        if not evidence and _needs_live_tools(question):
            contents.append(dict(reply))
            contents.append({"role": "user", "parts": [{"text": (
                "Do not answer from memory or earlier messages. Call the appropriate live console tool(s) now "
                "(such as open_positions, overview, subaccounts, or closed_trades) before answering.")}]})
            reply, pending_calls = self._run_tool_loop(contents, system=system, evidence=evidence)
        if pending_calls and not _text_of(reply).strip():
            reply = self.model.generate(contents, system=system, tools=())
        text = _text_of(reply).strip() or "I could not produce an answer."
        missing = unsupported_numbers(text, evidence, question)
        if missing:
            contents.append(dict(reply))
            contents.append({"role": "user", "parts": [{"text": (
                "These numbers in your answer do not appear in the tool results: " + ", ".join(missing)
                + ". Rewrite the answer using only figures from the tool results.")}]})
            revised = _text_of(self.model.generate(contents, system=system, tools=())).strip()
            if revised:
                text = revised
            still = unsupported_numbers(text, evidence, question)
            if still:
                text += f"\n\n(Not verified against console data: {', '.join(still)})"
        if not evidence and _needs_live_tools(question):
            text += "\n\n(Note: live console tools were not queried for this reply.)"
        history.extend([{"role": "user", "parts": [{"text": question}]},
                        {"role": "model", "parts": [{"text": text}]}])
        del history[: max(0, len(history) - 2 * self.history_turns)]
        self._history_updated_at[conversation] = self.monotonic()
        return text

    def reset(self, conversation: str = "default") -> None:
        self._history.pop(conversation, None)
        self._history_updated_at.pop(conversation, None)


def evidence_summary(evidence: Sequence[Any]) -> str:  # pragma: no cover - debugging aid
    return json.dumps(list(evidence), indent=1, default=str)[:4000]
