"""Answer questions about the QuantBrain consoles with read-only tool calls.

Flow per question: the model chooses tools (only the declared read-only
console tools can run), reads their results, and answers. Every number in the
answer must appear in the tool results; if one does not, the model is asked to
correct it once, and any figure still unsupported is flagged in the reply.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from agent.assistant.console_tools import TOOL_DECLARATIONS, ConsoleTools, run_tool
from agent.llm import ChatModel

SYSTEM_PROMPT = """You are the operator's assistant for QuantBrain, an automated FX trading system with two consoles: DEMO (practice money) and LIVE (real money).

Rules:
- Answer only from the results of your tools. Never guess or invent numbers, prices, trades or statuses. If the tools do not have it, say so.
- Always say whether information is from DEMO or LIVE. Treat LIVE as the important one.
- You can access all authorized subaccounts via the 'subaccounts' and 'overview' tools, and closed trades across all subaccounts via 'closed_trades'. Distinguish subaccounts by name or masked ID.
- You can only read. You cannot place, close or modify trades, or change any setting. If asked to, say you cannot and that the operator must use the console.
- If a console is not reachable, say so plainly.
- Be brief: this is a Telegram chat. Use short lines, no tables, no markdown headers. Give currency with amounts.
- Times in the data are UTC; say "UTC".
Current time: {now} UTC."""

MAX_TOOL_ROUNDS = 4
_NUMBER = re.compile(r"(?<![\w.])[-+]?\d[\d,]*\.\d+|(?<![\w.])[-+]?\d{3,}(?:,\d{3})*(?![\d.])")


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


@dataclass
class Assistant:
    model: ChatModel
    tools: ConsoleTools
    history_turns: int = 6
    _history: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def answer(self, question: str, conversation: str = "default") -> str:
        system = SYSTEM_PROMPT.format(now=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
        history = self._history.setdefault(conversation, [])
        contents: list[dict[str, Any]] = [*history, {"role": "user", "parts": [{"text": question}]}]
        evidence: list[Any] = []
        reply: Mapping[str, Any] = {}
        for _ in range(MAX_TOOL_ROUNDS + 1):
            reply = self.model.generate(contents, system=system, tools=TOOL_DECLARATIONS)
            calls = [part["functionCall"] for part in reply.get("parts", []) if "functionCall" in part]
            if not calls:
                break
            contents.append(dict(reply))  # keep the model's parts verbatim (incl. thought signatures)
            responses = []
            for call in calls:
                result = run_tool(self.tools, call.get("name", ""), call.get("args") or {})
                evidence.append(result)
                responses.append({"functionResponse": {"name": call.get("name"), "response": {"result": result}}})
            contents.append({"role": "user", "parts": responses})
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
        history.extend([{"role": "user", "parts": [{"text": question}]},
                        {"role": "model", "parts": [{"text": text}]}])
        del history[: max(0, len(history) - 2 * self.history_turns)]
        return text

    def reset(self, conversation: str = "default") -> None:
        self._history.pop(conversation, None)


def evidence_summary(evidence: Sequence[Any]) -> str:  # pragma: no cover - debugging aid
    return json.dumps(list(evidence), indent=1, default=str)[:4000]
