"""Direct OANDA execution loop for the active QuantBrain Profile 5 strategy."""

from __future__ import annotations

import argparse
import logging
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol

from quantbrain.brokers.oanda import OandaBroker, OandaConfig
from quantbrain.market.snapshots import QuantBrainSnapshotBuilder
from quantbrain.observability import (
    configure_logging,
    log_event,
    logging_settings_from_environment,
    reset_log_context,
    set_log_context,
)
from quantbrain.performance import OandaPerformanceMonitor
from quantbrain.strategies.profile5 import (
    PROFILE5_MODEL_THRESHOLD,
    Profile5Config,
    Profile5QuantBrainStrategy,
)


LOGGER = logging.getLogger("quantbrain.oanda")


class InferenceProcessor(Protocol):
    def process_request(self, request: Mapping[str, Any]) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class OandaTraderSettings:
    strategy_id: str = "oanda_brain_trend_001"
    instrument: str = "EUR_USD"
    units: float = 1000.0
    candle_price: str = "B"
    # A long warm-up makes first-price-seeded MetaTrader EMAs converge before
    # the final 50-bar decision window. MT5 normally has much deeper history.
    candle_count: int = 1500
    poll_seconds: float = 60.0

    def __post_init__(self) -> None:
        if not self.strategy_id:
            raise ValueError("strategy_id is required")
        if not self.instrument:
            raise ValueError("instrument is required")
        if self.units <= 0:
            raise ValueError("units must be positive")
        if self.candle_price not in {"M", "B", "A"}:
            raise ValueError("candle_price must be M, B, or A")
        if self.candle_count < 260 or self.candle_count > 5000:
            raise ValueError("candle_count must be between 260 and 5000")
        if self.poll_seconds <= 0:
            raise ValueError("poll_seconds must be positive")


class OandaTrader:
    """Fetch data, ask QuantBrain, and optionally execute one OANDA order."""

    def __init__(
        self,
        broker: OandaBroker,
        inference_engine: InferenceProcessor,
        settings: OandaTraderSettings | None = None,
        performance_monitor: OandaPerformanceMonitor | None = None,
    ) -> None:
        self.broker = broker
        self.inference_engine = inference_engine
        self.settings = settings or OandaTraderSettings()
        self.snapshot_builder = QuantBrainSnapshotBuilder()
        self.strategy = Profile5QuantBrainStrategy(
            Profile5Config(strategy_id=self.settings.strategy_id, units=self.settings.units)
        )
        self.performance_monitor = performance_monitor
        self._last_signal_id: str | None = None

    def run_once(self) -> Mapping[str, Any]:
        cycle_id = uuid.uuid4().hex
        started = time.perf_counter()
        context_token = set_log_context(
            cycle_id=cycle_id,
            broker="oanda",
            strategy_id=self.settings.strategy_id,
            instrument=self.settings.instrument,
        )
        try:
            return self._run_cycle(cycle_id, started)
        finally:
            reset_log_context(context_token)

    def _run_cycle(self, cycle_id: str, started: float) -> Mapping[str, Any]:
        log_event(
            LOGGER,
            logging.INFO,
            "trading.cycle.started",
            cycle_id=cycle_id,
            broker="oanda",
            strategy_id=self.settings.strategy_id,
            instrument=self.settings.instrument,
            order_submission_enabled=self.broker.config.allow_order_submission,
        )
        if self.performance_monitor is not None:
            try:
                self.performance_monitor.capture()
            except Exception as exc:
                # Monitoring must never prevent a trading decision.
                log_event(
                    LOGGER,
                    logging.ERROR,
                    "performance.capture.failed",
                    exc_info=True,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
        h1_candles = self.broker.get_candles(
            self.settings.instrument,
            "H1",
            self.settings.candle_count,
            self.settings.candle_price,
        )
        h4_candles = self.broker.get_candles(
            self.settings.instrument,
            "H4",
            self.settings.candle_count,
            self.settings.candle_price,
        )
        quote = self.broker.get_quote(self.settings.instrument)
        h1_snapshot = self.snapshot_builder.build(h1_candles, "H1")
        h4_snapshot = self.snapshot_builder.build(h4_candles, "H4")
        log_event(
            LOGGER,
            logging.INFO,
            "market.context.ready",
            cycle_id=cycle_id,
            broker="oanda",
            instrument=self.settings.instrument,
            quote_time=quote.time,
            bid=quote.bid,
            ask=quote.ask,
            tradeable=quote.tradeable,
            h1_latest_time=h1_snapshot["time"],
            h4_latest_time=h4_snapshot["time"],
            h1_candle_count=len(h1_snapshot["candles"]),
            h4_candle_count=len(h4_snapshot["candles"]),
        )
        candidate = self.strategy.find_candidate(h1_snapshot, h4_snapshot, quote)
        if candidate is None:
            return self._complete_cycle(
                cycle_id,
                started,
                {"status": "NO_SIGNAL", "instrument": self.settings.instrument},
            )

        intent = self.strategy.build_order_intent(candidate, self.settings.instrument)
        set_log_context(correlation_id=intent.client_order_id)
        log_event(
            LOGGER,
            logging.INFO,
            "signal.candidate.created",
            cycle_id=cycle_id,
            correlation_id=intent.client_order_id,
            broker="oanda",
            strategy_id=intent.strategy_id,
            instrument=intent.instrument,
            signal_time=candidate.signal_time,
            side=intent.side.value,
            signal_price=candidate.signal_price,
            units=intent.units,
            stop_loss=intent.stop_loss,
            take_profit=intent.take_profit,
            risk_atr_timeframe="H1_CLOSED",
            legacy_magic=candidate.legacy_magic,
        )
        if intent.client_order_id == self._last_signal_id:
            return self._complete_cycle(
                cycle_id,
                started,
                {"status": "DUPLICATE_SIGNAL", "client_order_id": intent.client_order_id},
            )
        self._last_signal_id = intent.client_order_id

        request = self.strategy.build_inference_request(candidate, h1_snapshot, h4_snapshot)
        log_event(
            LOGGER,
            logging.INFO,
            "inference.requested",
            cycle_id=cycle_id,
            correlation_id=intent.client_order_id,
            broker="oanda",
            strategy_id=intent.strategy_id,
        )
        decision = self.inference_engine.process_request(request)
        if decision.get("status") != "OK":
            return self._complete_cycle(
                cycle_id,
                started,
                {
                    "status": "INFERENCE_ERROR",
                    "client_order_id": intent.client_order_id,
                    "error": decision.get("error", "unknown inference error"),
                },
                logging.ERROR,
            )

        result = decision.get("result", {})
        if not result.get("verdict", False):
            return self._complete_cycle(
                cycle_id,
                started,
                {
                    "status": "REJECTED_BY_BRAIN",
                    "client_order_id": intent.client_order_id,
                    "probability": result.get("probability"),
                    "threshold": result.get("threshold"),
                },
            )

        # OANDA's client order ID makes a restarted process idempotent too.
        existing = self.broker.get_order(intent.client_order_id)
        if existing is not None:
            return self._complete_cycle(
                cycle_id,
                started,
                {
                    "status": "ORDER_ALREADY_EXISTS",
                    "client_order_id": intent.client_order_id,
                    "broker_order_id": existing.get("id"),
                },
                logging.WARNING,
            )

        if not self.broker.config.allow_order_submission:
            return self._complete_cycle(
                cycle_id,
                started,
                {
                    "status": "DRY_RUN_APPROVED",
                    "client_order_id": intent.client_order_id,
                    "side": intent.side.value,
                    "units": intent.units,
                    "stop_loss": intent.stop_loss,
                    "take_profit": intent.take_profit,
                    "probability": result.get("probability"),
                },
            )

        execution = self.broker.submit_order(intent)
        return self._complete_cycle(
            cycle_id,
            started,
            {
                "status": "ORDER_ACCEPTED" if execution.accepted else "ORDER_REJECTED",
                "client_order_id": intent.client_order_id,
                "broker_order_id": execution.broker_order_id,
                "message": execution.message,
            },
            logging.INFO if execution.accepted else logging.WARNING,
        )

    def _complete_cycle(
        self,
        cycle_id: str,
        started: float,
        result: Mapping[str, Any],
        level: int = logging.INFO,
    ) -> Mapping[str, Any]:
        completed = {"cycle_id": cycle_id, **result}
        log_event(
            LOGGER,
            level,
            "trading.cycle.completed",
            broker="oanda",
            strategy_id=self.settings.strategy_id,
            instrument=self.settings.instrument,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
            **completed,
        )
        return completed

    def run_forever(self) -> None:
        while True:
            try:
                self.run_once()
            except Exception as exc:
                log_event(
                    LOGGER,
                    logging.ERROR,
                    "trading.cycle.failed",
                    exc_info=True,
                    broker="oanda",
                    strategy_id=self.settings.strategy_id,
                    instrument=self.settings.instrument,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
            time.sleep(self.settings.poll_seconds)


def build_from_environment() -> OandaTrader:
    account_id = _required_environment("OANDA_ACCOUNT_ID")
    api_token = _required_environment("OANDA_API_TOKEN")
    environment = os.getenv("OANDA_ENVIRONMENT", "practice").strip().lower()
    allow_orders = _environment_bool("QB_ENABLE_ORDER_SUBMISSION", False)
    if environment == "live" and allow_orders:
        confirmation = os.getenv("QB_LIVE_TRADING_CONFIRMATION", "")
        if confirmation != "I_UNDERSTAND_LIVE_ORDERS":
            raise ValueError(
                "live order submission requires "
                "QB_LIVE_TRADING_CONFIRMATION=I_UNDERSTAND_LIVE_ORDERS"
            )

    broker = OandaBroker(
        OandaConfig(
            account_id=account_id,
            api_token=api_token,
            environment=environment,
            allow_order_submission=allow_orders,
            timeout_seconds=float(os.getenv("QB_OANDA_TIMEOUT_SECONDS", "15")),
        )
    )
    settings = OandaTraderSettings(
        strategy_id=os.getenv("QB_OANDA_STRATEGY_ID", "oanda_brain_trend_001").strip(),
        instrument=os.getenv("QB_OANDA_INSTRUMENT", "EUR_USD").strip(),
        units=float(os.getenv("QB_OANDA_UNITS", "1000")),
        candle_price=os.getenv("QB_OANDA_CANDLE_PRICE", "B").strip().upper(),
        candle_count=int(os.getenv("QB_OANDA_CANDLE_COUNT", "1500")),
        poll_seconds=float(os.getenv("QB_OANDA_POLL_SECONDS", "60")),
    )
    model_path = Path(_required_environment("QB_OANDA_MODEL_PATH")).expanduser().resolve()
    if not model_path.is_file():
        raise ValueError(f"QB_OANDA_MODEL_PATH does not exist: {model_path}")
    threshold = float(os.getenv("QB_OANDA_MODEL_THRESHOLD", str(PROFILE5_MODEL_THRESHOLD)))
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("QB_OANDA_MODEL_THRESHOLD must be between 0 and 1")

    from production.inference_engine import InferenceEngine
    from production.strategies.trend_following_engine import TrendFollowingEngine

    inference_engine = InferenceEngine()
    inference_engine.register_strategy(
        strategy_id=settings.strategy_id,
        strategy_class=TrendFollowingEngine,
        model_path=str(model_path),
        threshold=threshold,
        config={"primary_tf": 16385, "secondary_tf": 16388, "time_limit": 48},
    )
    if settings.strategy_id not in inference_engine.registry:
        raise ValueError("the configured OANDA model could not be loaded")

    default_state_path = Path(os.getenv("QB_LOG_DIR", "logs")) / "oanda_performance_state.json"
    performance_monitor = OandaPerformanceMonitor(
        broker,
        state_path=os.getenv("QB_PERFORMANCE_STATE_PATH", str(default_state_path)),
        poll_seconds=float(os.getenv("QB_PERFORMANCE_POLL_SECONDS", "300")),
    )
    return OandaTrader(broker, inference_engine, settings, performance_monitor)


def _required_environment(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required")
    return value


def _environment_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="run one decision cycle and exit")
    parser.add_argument("--log-level", help="override QB_LOG_LEVEL")
    parser.add_argument("--log-dir", help="override QB_LOG_DIR")
    parser.add_argument("--no-console", action="store_true", help="write JSONL logs only")
    args = parser.parse_args()
    log_settings = logging_settings_from_environment()
    if args.log_level:
        log_settings["level"] = args.log_level
    if args.log_dir:
        log_settings["log_dir"] = args.log_dir
    if args.no_console:
        log_settings["console"] = False
    log_path = configure_logging(**log_settings)
    log_event(
        LOGGER,
        logging.INFO,
        "system.starting",
        service="oanda_trader",
        log_path=str(log_path),
        run_mode="once" if args.once else "continuous",
    )
    try:
        trader = build_from_environment()
        log_event(
            LOGGER,
            logging.INFO,
            "system.ready",
            service="oanda_trader",
            broker="oanda",
            environment=trader.broker.config.environment,
            strategy_id=trader.settings.strategy_id,
            instrument=trader.settings.instrument,
            order_submission_enabled=trader.broker.config.allow_order_submission,
        )
        if args.once:
            trader.run_once()
        else:
            trader.run_forever()
    except (TypeError, ValueError) as exc:
        log_event(LOGGER, logging.ERROR, "system.configuration_error", error_type=type(exc).__name__, error=str(exc))
        return 2
    except Exception as exc:
        log_event(
            LOGGER,
            logging.ERROR,
            "system.failed",
            exc_info=True,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
