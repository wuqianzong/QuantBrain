"""Read-only tools over the QuantBrain console's local HTTP API.

Every tool only reads (HTTP GET) from consoles on this machine. Nothing here
can place orders or change settings: there is no write path in this module, so
that guarantee is enforced by code, not by the model's instructions. Account
IDs, tokens and internal paths are removed before anything reaches the model.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

Fetch = Callable[[str], Any]
_ROUTINE = re.compile(r"^(Profile 1/2 evaluation started|Rule cycle complete|Account snapshot and new OANDA)")
_ACCOUNT_ID = re.compile(r"\b\d{3}-\d{3}-\d{5,9}-\d{3}\b")


def http_get_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=35) as response:
        return json.loads(response.read().decode("utf-8"))


def _redact(value: Any) -> Any:
    """Drop identifiers the model never needs and mask any account-ID-like text."""
    if isinstance(value, Mapping):
        return {k: _redact(v) for k, v in value.items()
                if k not in {"account_id", "selected_rule_account_id", "account_key", "ledger_path", "client_order_id",
                             "entry_client_order_id", "parameter_hash", "token"}}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return _ACCOUNT_ID.sub("[account]", value)
    return value


class ConsoleTools:
    def __init__(self, consoles: Mapping[str, str], fetch: Fetch = http_get_json) -> None:
        self.consoles = dict(consoles)
        self.fetch = fetch

    # --- plumbing --------------------------------------------------------------

    def _instances(self, instance: str | None) -> list[str]:
        name = (instance or "all").strip().lower()
        if name in {"all", "both", ""}:
            return list(self.consoles)
        if name not in self.consoles:
            raise ValueError(f"unknown console '{instance}'; use one of {', '.join(self.consoles)} or all")
        return [name]

    def _status(self, name: str) -> Mapping[str, Any]:
        return self.fetch(f"{self.consoles[name]}/api/status")

    def _each(self, instance: str | None, build: Callable[[str], Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name in self._instances(instance):
            try:
                result[name] = build(name)
            except (urllib.error.URLError, OSError, ValueError, KeyError) as error:
                result[name] = {"available": False, "error": f"console not reachable or failed: {type(error).__name__}"}
        return _redact(result)

    # --- tools -------------------------------------------------------------------

    def overview(self, instance: str | None = "all") -> dict[str, Any]:
        def build(name: str) -> dict[str, Any]:
            s = self._status(name)
            account, safety = s.get("account", {}), s.get("safety", {})
            workers = {k: {"state": v.get("state"), "last_error": v.get("last_error"),
                           "last_completed_at": v.get("last_completed_at")} for k, v in (s.get("workers") or {}).items()}
            selected = (s.get("accounts") or {}).get("selected_rule_account_id")
            rule_based = (s.get("accounts") or {}).get("rule_based") or []
            subaccounts_summary = []
            for acc in rule_based:
                raw_id = acc.get("account_id")
                is_active = bool(raw_id and raw_id == selected)
                balance = account.get("balance") if is_active else acc.get("balance")
                nav = account.get("nav") if is_active else acc.get("nav")
                subaccounts_summary.append({
                    "name": acc.get("name"),
                    "masked_account_id": acc.get("masked_account_id"),
                    "currency": acc.get("currency"),
                    "balance": balance,
                    "nav": nav,
                    "unrealized_pl": account.get("unrealized_pl") if is_active else acc.get("unrealized_pl"),
                    "open_trade_count": account.get("open_trade_count") if is_active else acc.get("open_trade_count"),
                    "is_active_trading_account": is_active,
                    "available": acc.get("available", True),
                })
            return {
                "environment": s.get("instance", {}).get("environment"),
                "connected": account.get("connected"),
                "account_name": account.get("name"),
                "currency": account.get("currency"),
                "balance": account.get("balance"),
                "nav": account.get("nav"),
                "unrealized_pl": account.get("unrealized_pl"),
                "open_trade_count": account.get("open_trade_count"),
                "pending_order_count": account.get("pending_order_count"),
                "subaccount_count": len(subaccounts_summary) if subaccounts_summary else 1,
                "subaccounts": subaccounts_summary,
                "new_entries_enabled": safety.get("entry_execution_enabled"),
                "live_trading_allowed": safety.get("live_trading_allowed"),
                "maximum_order_units": safety.get("maximum_order_units"),
                "workers": workers,
                "drift_status": (s.get("drift") or {}).get("status"),
                "performance_monitor_healthy": (s.get("performance_monitor") or {}).get("healthy"),
            }
        return self._each(instance, build)

    def subaccounts(self, instance: str | None = "all") -> dict[str, Any]:
        def build(name: str) -> list[dict[str, Any]]:
            s = self._status(name)
            selected = (s.get("accounts") or {}).get("selected_rule_account_id")
            rule_based = (s.get("accounts") or {}).get("rule_based") or []
            if not rule_based:
                acc = s.get("account", {})
                return [{
                    "name": acc.get("name"),
                    "masked_account_id": acc.get("account_id"),
                    "currency": acc.get("currency"),
                    "balance": acc.get("balance"),
                    "nav": acc.get("nav"),
                    "unrealized_pl": acc.get("unrealized_pl"),
                    "open_trade_count": acc.get("open_trade_count"),
                    "pending_order_count": acc.get("pending_order_count"),
                    "is_active_trading_account": True,
                    "available": acc.get("connected", True),
                }]
            items = []
            for acc in rule_based:
                raw_id = acc.get("account_id")
                is_active = bool(raw_id and raw_id == selected)
                balance = acc.get("balance")
                nav = acc.get("nav")
                unrealized_pl = acc.get("unrealized_pl")
                open_trade_count = acc.get("open_trade_count")
                pending_order_count = acc.get("pending_order_count")
                if is_active and s.get("account"):
                    main_acc = s["account"]
                    if main_acc.get("balance") is not None:
                        balance = main_acc.get("balance")
                    if main_acc.get("nav") is not None:
                        nav = main_acc.get("nav")
                    if main_acc.get("unrealized_pl") is not None:
                        unrealized_pl = main_acc.get("unrealized_pl")
                    if main_acc.get("open_trade_count") is not None:
                        open_trade_count = main_acc.get("open_trade_count")
                    if main_acc.get("pending_order_count") is not None:
                        pending_order_count = main_acc.get("pending_order_count")
                items.append({
                    "name": acc.get("name"),
                    "masked_account_id": acc.get("masked_account_id"),
                    "currency": acc.get("currency"),
                    "balance": balance,
                    "nav": nav,
                    "unrealized_pl": unrealized_pl,
                    "open_trade_count": open_trade_count,
                    "pending_order_count": pending_order_count,
                    "is_active_trading_account": is_active,
                    "available": acc.get("available", True),
                })
            return items
        return self._each(instance, build)

    def open_positions(self, instance: str | None = "all") -> dict[str, Any]:
        def build(name: str) -> list[dict[str, Any]]:
            s = self._status(name)
            account = s.get("account", {})
            account_name = account.get("name")
            selected = (s.get("accounts") or {}).get("selected_rule_account_id")
            rule_based = (s.get("accounts") or {}).get("rule_based") or []
            active_sub = next((a for a in rule_based if selected and a.get("account_id") == selected), {})
            masked_id = active_sub.get("masked_account_id") or account.get("account_id")
            fields = ("trade_id", "instrument", "side", "units", "entry_price", "open_time", "unrealized_pl",
                      "stop_loss", "take_profit", "profile")
            positions = []
            for p in s.get("open_positions", []):
                if "error" in p:
                    positions.append({"error": p["error"]})
                    continue
                pos = {k: p.get(k) for k in fields}
                pos["account_name"] = p.get("account_name") or account_name
                pos["masked_account_id"] = p.get("masked_account_id") or masked_id
                positions.append(pos)
            return positions
        return self._each(instance, build)

    def closed_trades(self, instance: str | None = "all", count: int = 20) -> dict[str, Any]:
        count = max(1, min(int(count or 20), 100))

        def build(name: str) -> dict[str, Any]:
            status = self._status(name)
            subaccounts = (status.get("accounts") or {}).get("rule_based") or []
            account_ids = [acc["account_id"] for acc in subaccounts if acc.get("account_id") and acc.get("available", True)]
            if not account_ids:
                selected = (status.get("accounts") or {}).get("selected_rule_account_id")
                if selected:
                    account_ids = [selected]
            query = urllib.parse.urlencode({"accounts": ",".join(account_ids), "count": count})
            report = self.fetch(f"{self.consoles[name]}/api/reports/closed_trades?{query}")
            trades, totals = [], report.get("totals")
            for item in report.get("accounts", []):
                acc_name = item.get("name")
                masked_id = item.get("masked_account_id")
                for trade in item.get("trades", []):
                    trade_info = {k: trade.get(k) for k in ("trade_id", "instrument", "side", "units", "entry_price",
                                   "close_price", "open_time", "close_time", "realized_pl", "financing",
                                   "close_reason", "profile")}
                    trade_info["account_name"] = acc_name
                    trade_info["masked_account_id"] = masked_id
                    trades.append(trade_info)
            trades.sort(key=lambda t: str(t.get("close_time") or ""), reverse=True)
            account = status.get("account", {})
            return {
                "currency": account.get("currency"),
                "open_trade_count": account.get("open_trade_count"),
                "unrealized_pl": account.get("unrealized_pl"),
                "trades": trades[:count],
                "totals": totals,
            }
        return self._each(instance, build)

    def recent_activity(self, instance: str | None = "all", only_problems: bool = False, limit: int = 15) -> dict[str, Any]:
        limit = max(1, min(int(limit or 15), 50))

        def build(name: str) -> list[dict[str, Any]]:
            items = []
            for entry in reversed(self._status(name).get("activity", [])):
                if _ROUTINE.match(str(entry.get("message", ""))):
                    continue
                if only_problems and entry.get("level") not in {"WARNING", "ERROR"}:
                    continue
                items.append({k: entry.get(k) for k in ("timestamp", "source", "level", "message")})
                if len(items) >= limit:
                    break
            return items
        return self._each(instance, build)

    def drift(self, instance: str | None = "all") -> dict[str, Any]:
        return self._each(instance, lambda name: self.fetch(f"{self.consoles[name]}/api/drift"))

    def strategy_settings(self, instance: str | None = "all") -> dict[str, Any]:
        def build(name: str) -> list[dict[str, Any]]:
            pairs = (self._status(name).get("rule_pairs") or {}).get("pairs", [])
            return [{"instrument": p.get("instrument"), "active_profiles": p.get("active_profiles"),
                     "profile_1_units": p.get("profile_1_units"), "profile_2_units": p.get("profile_2_units")}
                    for p in pairs]
        return self._each(instance, build)


_INSTANCE = {"type": "STRING", "description": "Which console: 'demo' (practice/mock), 'live' (real), or 'all' (default all)."}

# Gemini function declarations (OpenAPI-style schema subset).
TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {"name": "overview", "description": "Account balance, NAV, unrealized P/L, open trade count, authorized subaccounts summary, whether new entries are enabled, worker health and drift status.",
     "parameters": {"type": "OBJECT", "properties": {"instance": _INSTANCE}}},
    {"name": "subaccounts", "description": "All authorized OANDA subaccounts with name, masked ID, currency, balance, NAV, open trade count, and which account is currently active for automated trading.",
     "parameters": {"type": "OBJECT", "properties": {"instance": _INSTANCE}}},
    {"name": "open_positions", "description": "Currently open/active trades (use this for open positions and unrealized P/L) with entry price, current stop-loss and take-profit, unrealized P/L, strategy profile, and account name.",
     "parameters": {"type": "OBJECT", "properties": {"instance": _INSTANCE}}},
    {"name": "closed_trades", "description": "ONLY already-closed historical trades across all authorized subaccounts with entry/close prices, realized P/L, close reason, account name, plus totals (also reports open_trade_count).",
     "parameters": {"type": "OBJECT", "properties": {"instance": _INSTANCE,
                    "count": {"type": "INTEGER", "description": "How many recent trades (1-100, default 20)."}}}},
    {"name": "recent_activity", "description": "Recent console events: entries, exits, stop changes, errors and warnings (routine cycle messages removed).",
     "parameters": {"type": "OBJECT", "properties": {"instance": _INSTANCE,
                    "only_problems": {"type": "BOOLEAN", "description": "Only warnings and errors."},
                    "limit": {"type": "INTEGER", "description": "Maximum events (1-50, default 15)."}}}},
    {"name": "drift", "description": "Strategy drift monitor: whether live results still match the backtested edge, per pair.",
     "parameters": {"type": "OBJECT", "properties": {"instance": _INSTANCE}}},
    {"name": "strategy_settings", "description": "Which pairs and strategy profiles are active and their position sizes.",
     "parameters": {"type": "OBJECT", "properties": {"instance": _INSTANCE}}},
]
TOOL_NAMES = frozenset(item["name"] for item in TOOL_DECLARATIONS)


def run_tool(tools: ConsoleTools, name: str, args: Mapping[str, Any]) -> Any:
    """Execute a declared read-only tool; anything else is refused."""
    if name not in TOOL_NAMES:
        return {"error": f"unknown tool '{name}'"}
    allowed = {"instance", "count", "only_problems", "limit"}
    kwargs = {k: v for k, v in dict(args or {}).items() if k in allowed}
    try:
        return getattr(tools, name)(**kwargs)
    except (TypeError, ValueError) as error:
        return {"error": str(error)}
