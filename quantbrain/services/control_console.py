"""Local web console for controlling QuantBrain on an OANDA practice account."""

from __future__ import annotations

import argparse
from collections import deque
import html
import ipaddress
import json
import logging
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from quantbrain.brokers.oanda import OandaBroker, OandaConfig
from quantbrain.control import STRATEGY_IDS, StrategyControlStore
from quantbrain.observability import configure_logging, log_event, logging_settings_from_environment
from quantbrain.services.oanda_h3_shadow import OandaH3ShadowSettings, OandaH3ShadowTrader
from quantbrain.services.oanda_rule_based_trend import (
    OandaRuleBasedTrendTrader,
    RuleBasedOandaSettings,
)


LOGGER = logging.getLogger("quantbrain.control_console")
STATIC_DIR = Path(__file__).resolve().parents[1] / "console_static"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _masked_account_id(account_id: str) -> str:
    if len(account_id) <= 4:
        return account_id
    return f"••••{account_id[-4:]}"


@dataclass
class WorkerStatus:
    state: str = "WAITING"
    last_started_at: str | None = None
    last_completed_at: str | None = None
    next_run_at: str | None = None
    last_error: str | None = None
    last_result: Mapping[str, Any] | None = None


class PracticeStrategySupervisor:
    """Run console-managed strategies without ever accepting a live broker."""

    def __init__(
        self,
        broker: OandaBroker,
        shadow_broker: OandaBroker,
        store: StrategyControlStore,
        rule_settings: RuleBasedOandaSettings,
        shadow_settings: OandaH3ShadowSettings,
    ) -> None:
        if broker.config.environment != "practice" or shadow_broker.config.environment != "practice":
            raise ValueError("the control console only supports OANDA practice accounts")
        if shadow_broker.config.allow_order_submission:
            raise ValueError("the H3 shadow broker must not allow orders")
        self.broker = broker
        self.store = store
        self._base_rule_settings = rule_settings
        self._base_shadow_settings = shadow_settings
        self._rule_trader = OandaRuleBasedTrendTrader(broker, rule_settings)
        self._shadow_trader = OandaH3ShadowTrader(shadow_broker, shadow_settings)
        self._lock = threading.RLock()
        self._cycle_lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._force_rule = False
        self._force_shadow = False
        self._statuses = {
            "rule_based": WorkerStatus(),
            "profile_5_h3_shadow": WorkerStatus(state="PAUSED"),
        }
        self._activity: deque[dict[str, Any]] = deque(maxlen=100)
        self._account_cache: tuple[float, dict[str, Any]] | None = None
        persisted_execution = bool(self.store.load()["practice_execution_enabled"])
        self.broker.config = replace(
            self.broker.config, allow_order_submission=persisted_execution
        )

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._scheduler, name="quantbrain-strategy-supervisor", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def configuration_changed(self) -> None:
        with self._lock:
            self._force_rule = True
            self._force_shadow = True
        self._wake.set()

    def set_practice_execution(self, enabled: bool) -> dict[str, Any]:
        """Change execution only between complete strategy cycles."""

        with self._cycle_lock:
            state = self.store.set_practice_execution(enabled)
            self.broker.config = replace(
                self.broker.config, allow_order_submission=enabled
            )
            with self._lock:
                self._account_cache = None
        self._wake.set()
        self.record_activity(
            "control",
            "WARNING" if enabled else "INFO",
            "Practice execution enabled" if enabled else "Practice execution disabled",
            {"enabled": enabled},
        )
        return state

    def record_activity(
        self,
        source: str,
        level: str,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._activity.append(
                {
                    "timestamp": _utc_now(),
                    "source": source,
                    "level": level,
                    "message": message,
                    "details": dict(details or {}),
                }
            )

    def run_now(self, group: str) -> None:
        if group not in {"rule_based", "profile_5_h3_shadow"}:
            raise ValueError("unknown strategy group")
        if (
            group == "profile_5_h3_shadow"
            and not self.store.load()["strategies"]["profile_5_h3_shadow"]["enabled"]
        ):
            raise ValueError("enable Profile 5 H3 shadow before requesting a cycle")
        with self._lock:
            if group == "rule_based":
                self._force_rule = True
            else:
                self._force_shadow = True
        self._wake.set()

    def account_status(self, *, maximum_age: float = 10.0) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if self._account_cache and now - self._account_cache[0] < maximum_age:
                return dict(self._account_cache[1])
        try:
            summary = self.broker.get_account_summary()
            payload = {
                "connected": True,
                "name": str(summary.get("alias") or "Unnamed OANDA practice account"),
                "account_id": _masked_account_id(self.broker.config.account_id),
                "environment": "PRACTICE",
                "currency": summary.get("currency"),
                "balance": summary.get("balance"),
                "nav": summary.get("NAV"),
                "unrealized_pl": summary.get("unrealizedPL"),
                "open_trade_count": summary.get("openTradeCount"),
                "pending_order_count": summary.get("pendingOrderCount"),
                "hedging_enabled": summary.get("hedgingEnabled"),
                "orders_enabled": self.broker.config.allow_order_submission,
                "checked_at": _utc_now(),
            }
        except Exception as exc:
            payload = {
                "connected": False,
                "name": "OANDA practice account unavailable",
                "account_id": _masked_account_id(self.broker.config.account_id),
                "environment": "PRACTICE",
                "orders_enabled": self.broker.config.allow_order_submission,
                "error": str(exc),
                "checked_at": _utc_now(),
            }
        with self._lock:
            self._account_cache = (now, payload)
        return dict(payload)

    def public_status(self) -> dict[str, Any]:
        control = self.store.load()
        with self._lock:
            workers = {name: asdict(status) for name, status in self._statuses.items()}
            activity = list(reversed(self._activity))[:40]
        return {
            "account": self.account_status(),
            "control": control,
            "workers": workers,
            "activity": activity,
            "safety": {
                "practice_only": True,
                "disabled_rule_strategy_behavior": (
                    "New entries stop; existing positions keep their protective exit management."
                ),
                "h3_shadow_can_submit_orders": False,
            },
        }

    def _scheduler(self) -> None:
        next_rule = 0.0
        next_shadow = 0.0
        while not self._stop.is_set():
            state = self.store.load()
            strategies = state["strategies"]
            now = time.monotonic()
            with self._lock:
                force_rule, force_shadow = self._force_rule, self._force_shadow
                self._force_rule = self._force_shadow = False
            if force_rule or now >= next_rule:
                enabled = tuple(
                    profile
                    for profile in (1, 2)
                    if strategies[f"profile_{profile}"]["enabled"]
                )
                p1 = strategies["profile_1"]["parameters"]
                p2 = strategies["profile_2"]["parameters"]
                self._rule_trader.settings = replace(
                    self._base_rule_settings,
                    enabled_profiles=enabled,
                    profile_1_units=float(p1["units"]),
                    profile_2_units=float(p2["units"]),
                    profile_1_risk_multiplier=float(p1["risk_multiplier"]),
                    profile_2_risk_multiplier=float(p2["risk_multiplier"]),
                )
                self._run_worker("rule_based", self._rule_trader.run_once)
                next_rule = time.monotonic() + self._base_rule_settings.poll_seconds
            shadow = strategies["profile_5_h3_shadow"]
            if shadow["enabled"] and (force_shadow or now >= next_shadow):
                interval = float(shadow["parameters"]["poll_seconds"])
                self._shadow_trader.settings = replace(
                    self._base_shadow_settings, poll_seconds=interval
                )
                self._run_worker("profile_5_h3_shadow", self._shadow_trader.run_once)
                next_shadow = time.monotonic() + interval
            elif not shadow["enabled"]:
                next_shadow = 0.0
                with self._lock:
                    if self._statuses["profile_5_h3_shadow"].state != "RUNNING":
                        self._statuses["profile_5_h3_shadow"].state = "PAUSED"
                        self._statuses["profile_5_h3_shadow"].next_run_at = None
            with self._lock:
                self._statuses["rule_based"].next_run_at = datetime.fromtimestamp(
                    time.time() + max(0.0, next_rule - time.monotonic()), timezone.utc
                ).isoformat().replace("+00:00", "Z")
                if shadow["enabled"]:
                    self._statuses["profile_5_h3_shadow"].next_run_at = datetime.fromtimestamp(
                        time.time() + max(0.0, next_shadow - time.monotonic()), timezone.utc
                    ).isoformat().replace("+00:00", "Z")
            self._wake.wait(timeout=1.0)
            self._wake.clear()

    def _run_worker(self, name: str, callback: Callable[[], Mapping[str, Any]]) -> None:
        with self._lock:
            status = self._statuses[name]
            status.state = "RUNNING"
            status.last_started_at = _utc_now()
            status.last_error = None
        self.record_activity(name, "INFO", self._worker_started_message(name))
        try:
            with self._cycle_lock:
                result = callback()
        except Exception as exc:
            with self._lock:
                status.state = "ERROR"
                status.last_error = f"{type(exc).__name__}: {exc}"
            log_event(
                LOGGER,
                logging.ERROR,
                "console.worker.failed",
                exc_info=True,
                worker=name,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            self.record_activity(
                name,
                "ERROR",
                f"Cycle failed: {type(exc).__name__}: {exc}",
            )
        else:
            with self._lock:
                status.state = "HEALTHY"
                status.last_result = dict(result)
                status.last_completed_at = _utc_now()
            message, details = self._completed_activity(name, result)
            self.record_activity(name, "INFO", message, details)

    @staticmethod
    def _worker_started_message(name: str) -> str:
        return (
            "Profile 1/2 evaluation started"
            if name == "rule_based"
            else "Profile 5 H3 shadow evaluation started"
        )

    @staticmethod
    def _completed_activity(
        name: str, result: Mapping[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        if name == "rule_based":
            labels = {
                "ENTRY_DISABLED": "entry off",
                "CRITERIA_NOT_MET": "criteria not met",
                "ENTRY_BLOCKED": "entry blocked by safeguard",
                "ENTRY_ACTION_CREATED": "entry action created",
            }
            entries = result.get("entry_results", {})
            p1 = labels.get(entries.get("profile_1", {}).get("status"), "unknown")
            p2 = labels.get(entries.get("profile_2", {}).get("status"), "unknown")
            risk = dict(result.get("risk_management", {}))
            actions = list(result.get("actions", []))
            action_text = (
                f"{len(actions)} action{'s' if len(actions) != 1 else ''}"
                if actions
                else "no order or exit action"
            )
            message = (
                f"Rule cycle complete — P1: {p1}; P2: {p2}; "
                f"{risk.get('open_positions_checked', 0)} open position(s) checked; "
                f"{action_text}."
            )
            return message, {
                "scope": result.get("scope"),
                "instrument": result.get("instrument"),
                "quote_time": result.get("quote_time"),
                "entry_results": entries,
                "risk_management": risk,
                "actions": actions,
            }
        instruments = result.get("instruments", {})
        open_count = sum(
            1
            for item in instruments.values()
            if isinstance(item, Mapping) and item.get("position_open")
        )
        message = (
            f"H3 shadow cycle complete — {len(instruments)} market(s) checked; "
            f"{open_count} paper position(s) open; "
            f"{result.get('closed_trades', 0)} total closed."
        )
        return message, {
            "instruments": instruments,
            "checkpoints": result.get("checkpoints"),
            "closed_trades": result.get("closed_trades"),
        }


class ConsoleApplication:
    def __init__(self, supervisor: PracticeStrategySupervisor, token: str | None = None) -> None:
        self.supervisor = supervisor
        self.store = supervisor.store
        self.token = token or secrets.token_urlsafe(32)

    def html(self) -> bytes:
        template = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return template.replace("__CONTROL_TOKEN__", html.escape(self.token, quote=True)).encode("utf-8")

    def update_strategy(self, strategy_id: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
        state = self.store.update_strategy(strategy_id, body)
        self.supervisor.configuration_changed()
        changed = state["strategies"][strategy_id]
        description: list[str] = []
        if "enabled" in body:
            description.append("enabled" if changed["enabled"] else "disabled")
        if "parameters" in body:
            description.append("parameters saved")
        self.supervisor.record_activity(
            "control",
            "INFO",
            f"{strategy_id.replace('_', ' ').title()} — {', '.join(description)}.",
            {
                "strategy_id": strategy_id,
                "enabled": changed["enabled"],
                "parameters": changed["parameters"],
                "control_revision": state["revision"],
            },
        )
        log_event(
            LOGGER,
            logging.INFO,
            "console.strategy_control.updated",
            strategy_id=strategy_id,
            enabled=changed["enabled"],
            parameters=changed["parameters"],
            control_revision=state["revision"],
        )
        return state

    def set_practice_execution(self, body: Mapping[str, Any]) -> Mapping[str, Any]:
        if set(body) != {"enabled"}:
            raise ValueError("execution request must contain only enabled")
        state = self.supervisor.set_practice_execution(body["enabled"])
        log_event(
            LOGGER,
            logging.WARNING,
            "console.practice_execution.updated",
            enabled=state["practice_execution_enabled"],
            control_revision=state["revision"],
        )
        return state


def make_handler(application: ConsoleApplication) -> type[BaseHTTPRequestHandler]:
    class ConsoleHandler(BaseHTTPRequestHandler):
        server_version = "QuantBrainConsole/0.1"

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/":
                self._send(application.html(), "text/html; charset=utf-8")
            elif path == "/api/status":
                self._json(HTTPStatus.OK, application.supervisor.public_status())
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_PATCH(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            prefix = "/api/strategies/"
            if path == "/api/execution":
                if not self._authorized():
                    return
                try:
                    body = self._read_json()
                    state = application.set_practice_execution(body)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._json(HTTPStatus.OK, {"control": state})
                return
            if not path.startswith(prefix):
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            if not self._authorized():
                return
            strategy_id = path[len(prefix) :]
            try:
                body = self._read_json()
                state = application.update_strategy(strategy_id, body)
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._json(HTTPStatus.OK, {"control": state})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            prefix = "/api/run/"
            if not path.startswith(prefix):
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            if not self._authorized():
                return
            try:
                application.supervisor.run_now(path[len(prefix) :])
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._json(HTTPStatus.ACCEPTED, {"status": "scheduled"})

        def _authorized(self) -> bool:
            if not secrets.compare_digest(
                self.headers.get("X-QuantBrain-Control-Token", ""), application.token
            ):
                self._json(HTTPStatus.FORBIDDEN, {"error": "invalid control token"})
                return False
            return True

        def _read_json(self) -> Mapping[str, Any]:
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0]
            if content_type != "application/json":
                raise ValueError("Content-Type must be application/json")
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 65536:
                raise ValueError("request body must be between 1 and 65536 bytes")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, Mapping):
                raise ValueError("request body must be an object")
            return body

        def _json(self, status: HTTPStatus, payload: Mapping[str, Any]) -> None:
            self._send(
                json.dumps(payload, separators=(",", ":")).encode("utf-8"),
                "application/json; charset=utf-8",
                status,
            )

        def _send(
            self,
            body: bytes,
            content_type: str,
            status: HTTPStatus = HTTPStatus.OK,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            LOGGER.debug("console.http " + format, *args)

    return ConsoleHandler


def _required_environment(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required")
    return value


def build_application() -> ConsoleApplication:
    environment = os.getenv("OANDA_ENVIRONMENT", "practice").strip().lower()
    if environment != "practice":
        raise ValueError("the strategy console refuses to start unless OANDA_ENVIRONMENT=practice")
    account_id = _required_environment("OANDA_ACCOUNT_ID")
    token = _required_environment("OANDA_API_TOKEN")
    timeout = float(os.getenv("QB_OANDA_TIMEOUT_SECONDS", "15"))
    broker = OandaBroker(OandaConfig(account_id, token, "practice", False, timeout))
    shadow_broker = OandaBroker(OandaConfig(account_id, token, "practice", False, timeout))
    store = StrategyControlStore(
        os.getenv("QB_CONSOLE_STATE_PATH", "logs/strategy_control.json")
    )
    rule_settings = RuleBasedOandaSettings(
        instrument=os.getenv("QB_RULE_INSTRUMENT", "EUR_USD").strip(),
        units=float(os.getenv("QB_RULE_UNITS", "1000")),
        risk_multiplier=float(os.getenv("QB_RULE_RISK_MULTIPLIER", "1")),
        candle_count=int(os.getenv("QB_RULE_CANDLE_COUNT", "1500")),
        candle_price=os.getenv("QB_RULE_CANDLE_PRICE", "B").strip().upper(),
        poll_seconds=float(os.getenv("QB_RULE_POLL_SECONDS", "60")),
        state_path=Path(os.getenv("QB_RULE_STATE_PATH", "logs/oanda_rule_based_state.json")),
        enabled_profiles=(),
    )
    shadow_settings = OandaH3ShadowSettings(
        candle_count=int(os.getenv("QB_H3_SHADOW_CANDLE_COUNT", "5000")),
        incremental_candle_count=int(os.getenv("QB_H3_SHADOW_INCREMENTAL_CANDLE_COUNT", "64")),
        poll_seconds=float(os.getenv("QB_H3_SHADOW_POLL_SECONDS", "300")),
        maximum_signal_lateness_seconds=float(os.getenv("QB_H3_SHADOW_MAX_SIGNAL_LATENESS_SECONDS", "600")),
        maximum_coverage_gap_seconds=float(os.getenv("QB_H3_SHADOW_MAX_COVERAGE_GAP_SECONDS", "900")),
        state_path=Path(os.getenv("QB_H3_SHADOW_STATE_PATH", "logs/oanda_h3_shadow_state.json")),
    )
    return ConsoleApplication(
        PracticeStrategySupervisor(broker, shadow_broker, store, rule_settings, shadow_settings)
    )


def _validate_loopback(host: str) -> None:
    if host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise ValueError("the practice console may bind only to localhost/loopback")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.getenv("QB_CONSOLE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("QB_CONSOLE_PORT", "8765")))
    args = parser.parse_args()
    configure_logging(**logging_settings_from_environment())
    try:
        _validate_loopback(args.host)
        application = build_application()
        server = ThreadingHTTPServer((args.host, args.port), make_handler(application))
    except (OSError, TypeError, ValueError) as exc:
        log_event(LOGGER, logging.ERROR, "console.configuration.failed", error=str(exc))
        return 2
    application.supervisor.start()
    log_event(
        LOGGER,
        logging.INFO,
        "console.started",
        url=f"http://{args.host}:{args.port}",
        environment="practice",
        order_submission_enabled=application.supervisor.broker.config.allow_order_submission,
    )
    print(f"QuantBrain practice console: http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        application.supervisor.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
