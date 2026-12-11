"""OANDA v20 REST adapter.

The adapter defaults to the practice endpoint and refuses to submit an order
unless ``allow_order_submission`` is explicitly enabled. API credentials are
accepted only through configuration/environment and are never logged.
"""

from __future__ import annotations

import json
import logging
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence

import certifi

from quantbrain.brokers.base import BrokerAdapter, BrokerError, OrderSubmissionDisabled
from quantbrain.domain import Candle, ExecutionResult, OrderIntent, OrderSide, OrderType, Quote
from quantbrain.observability import log_event


PRACTICE_URL = "https://api-fxpractice.oanda.com/v3"
LIVE_URL = "https://api-fxtrade.oanda.com/v3"
LOGGER = logging.getLogger("quantbrain.broker.oanda")


class JsonTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> Mapping[str, Any]: ...


class UrllibJsonTransport:
    def __init__(self) -> None:
        # Python.org macOS installs do not always inherit the Keychain CA set.
        # Certifi gives the unattended service an explicit, verified trust store
        # without weakening TLS verification.
        self._ssl_context = ssl.create_default_context(cafile=certifi.where())

    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> Mapping[str, Any]:
        request = urllib.request.Request(
            url=url,
            data=body,
            headers=dict(headers),
            method=method,
        )
        try:
            with urllib.request.urlopen(
                request,
                timeout=timeout,
                context=self._ssl_context,
            ) as response:
                payload = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            details = exc.read().decode("utf-8", errors="replace")
            raise BrokerError(f"OANDA HTTP {exc.code}: {details[:500]}") from exc
        except urllib.error.URLError as exc:
            raise BrokerError(f"OANDA connection failed: {exc.reason}") from exc

        try:
            result = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise BrokerError("OANDA returned invalid JSON") from exc
        if not isinstance(result, dict):
            raise BrokerError("OANDA returned an unexpected response")
        return result


@dataclass(frozen=True)
class OandaConfig:
    account_id: str
    api_token: str
    environment: str = "practice"
    allow_order_submission: bool = False
    timeout_seconds: float = 15.0

    def __post_init__(self) -> None:
        if not self.account_id or not self.api_token:
            raise ValueError("OANDA account ID and API token are required")
        if self.environment not in {"practice", "live"}:
            raise ValueError("OANDA environment must be 'practice' or 'live'")

    @property
    def base_url(self) -> str:
        return PRACTICE_URL if self.environment == "practice" else LIVE_URL


class OandaBroker(BrokerAdapter):
    name = "oanda"

    def __init__(
        self,
        config: OandaConfig,
        transport: JsonTransport | None = None,
    ) -> None:
        self.config = config
        self._transport = transport or UrllibJsonTransport()

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        started = time.perf_counter()
        url = f"{self.config.base_url}{path}"
        if query:
            url = f"{url}?{urllib.parse.urlencode(query)}"
        headers = {
            "Authorization": f"Bearer {self.config.api_token}",
            "Accept-Datetime-Format": "RFC3339",
            "Content-Type": "application/json",
            "User-Agent": "QuantBrain/0.1",
        }
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        safe_path = path.replace(
            urllib.parse.quote(self.config.account_id, safe="-"),
            "{account_id}",
        )
        log_event(
            LOGGER,
            logging.DEBUG,
            "broker.request.started",
            broker=self.name,
            environment=self.config.environment,
            method=method,
            path=safe_path,
            query=dict(query or {}),
        )
        try:
            response = self._transport.request(
                method,
                url,
                headers,
                body,
                self.config.timeout_seconds,
            )
        except Exception as exc:
            log_event(
                LOGGER,
                logging.ERROR,
                "broker.request.failed",
                exc_info=True,
                broker=self.name,
                environment=self.config.environment,
                method=method,
                path=safe_path,
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
                error_type=type(exc).__name__,
                error=str(exc),
            )
            raise
        log_event(
            LOGGER,
            logging.INFO,
            "broker.request.completed",
            broker=self.name,
            environment=self.config.environment,
            method=method,
            path=safe_path,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
            broker_request_id=response.get("requestID"),
        )
        return response

    def get_candles(
        self,
        instrument: str,
        granularity: str,
        count: int,
        price: str = "M",
    ) -> Sequence[Candle]:
        if count < 1 or count > 5000:
            raise ValueError("OANDA candle count must be between 1 and 5000")
        if price not in {"M", "B", "A"}:
            raise ValueError("price must be midpoint (M), bid (B), or ask (A)")

        response = self._request(
            "GET",
            f"/instruments/{urllib.parse.quote(instrument, safe='_')}/candles",
            query={"granularity": granularity, "count": count, "price": price},
        )
        candles = self._parse_candles(response, price)
        if not candles:
            raise BrokerError(f"OANDA returned no {granularity} candles for {instrument}")
        log_event(
            LOGGER,
            logging.INFO,
            "market.candles.received",
            broker=self.name,
            instrument=instrument,
            granularity=granularity,
            price_component=price,
            requested_count=count,
            received_count=len(candles),
            first_time=candles[0].time,
            last_time=candles[-1].time,
            last_complete=candles[-1].complete,
        )
        return candles

    def get_bid_ask_candles(
        self,
        instrument: str,
        granularity: str,
        count: int,
    ) -> tuple[list[Candle], list[Candle]]:
        """Fetch aligned bid and ask candles in one read-only OANDA request."""

        if count < 1 or count > 5000:
            raise ValueError("OANDA candle count must be between 1 and 5000")
        response = self._request(
            "GET",
            f"/instruments/{urllib.parse.quote(instrument, safe='_')}/candles",
            query={"granularity": granularity, "count": count, "price": "BA"},
        )
        bid = self._parse_candles(response, "B")
        ask = self._parse_candles(response, "A")
        if not bid or not ask:
            raise BrokerError(
                f"OANDA returned incomplete bid/ask {granularity} candles for {instrument}"
            )
        log_event(
            LOGGER,
            logging.INFO,
            "market.bid_ask_candles.received",
            broker=self.name,
            instrument=instrument,
            granularity=granularity,
            requested_count=count,
            bid_count=len(bid),
            ask_count=len(ask),
            first_time=bid[0].time,
            last_time=bid[-1].time,
            last_complete=bid[-1].complete and ask[-1].complete,
        )
        return bid, ask

    def get_bid_ask_candles_between(
        self,
        instrument: str,
        granularity: str,
        from_time: str,
        to_time: str,
    ) -> tuple[list[Candle], list[Candle]]:
        """Fetch one bounded historical bid/ask window in a single request."""

        if not from_time or not to_time or from_time >= to_time:
            raise ValueError("from_time must be earlier than to_time")
        response = self._request(
            "GET",
            f"/instruments/{urllib.parse.quote(instrument, safe='_')}/candles",
            query={
                "granularity": granularity,
                "from": from_time,
                "to": to_time,
                "price": "BA",
                "smooth": "false",
                "includeFirst": "true",
            },
        )
        bid = self._parse_candles(response, "B")
        ask = self._parse_candles(response, "A")
        if len(bid) != len(ask):
            raise BrokerError("OANDA returned misaligned bounded bid/ask candles")
        return bid, ask

    def get_candles_between(
        self,
        instrument: str,
        granularity: str,
        from_time: str,
        to_time: str,
        price: str = "M",
    ) -> Sequence[Candle]:
        """Fetch one bounded historical-candle window.

        Callers are responsible for keeping each window below OANDA's 5,000
        candle response limit. This form is useful for reproducible research
        downloads because both time bounds are explicit.
        """

        if not from_time or not to_time or from_time >= to_time:
            raise ValueError("from_time must be earlier than to_time")
        if price not in {"M", "B", "A"}:
            raise ValueError("price must be midpoint (M), bid (B), or ask (A)")

        response = self._request(
            "GET",
            f"/instruments/{urllib.parse.quote(instrument, safe='_')}/candles",
            query={
                "granularity": granularity,
                "from": from_time,
                "to": to_time,
                "price": price,
                "smooth": "false",
                "includeFirst": "true",
            },
        )
        candles = self._parse_candles(response, price)
        log_event(
            LOGGER,
            logging.INFO,
            "market.candles.window_received",
            broker=self.name,
            instrument=instrument,
            granularity=granularity,
            price_component=price,
            from_time=from_time,
            to_time=to_time,
            received_count=len(candles),
        )
        return candles

    @staticmethod
    def _parse_candles(response: Mapping[str, Any], price: str) -> list[Candle]:
        price_key = {"M": "mid", "B": "bid", "A": "ask"}[price]
        candles: list[Candle] = []
        for item in response.get("candles", []):
            values = item.get(price_key)
            if not values:
                continue
            candles.append(
                Candle(
                    time=str(item["time"]),
                    open=float(values["o"]),
                    high=float(values["h"]),
                    low=float(values["l"]),
                    close=float(values["c"]),
                    volume=float(item.get("volume", 0)),
                    complete=bool(item.get("complete", False)),
                )
            )
        return candles

    def get_quote(self, instrument: str) -> Quote:
        response = self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/pricing",
            query={"instruments": instrument},
        )
        prices = response.get("prices", [])
        if not prices:
            raise BrokerError(f"OANDA returned no price for {instrument}")
        price = prices[0]
        bids = price.get("bids", [])
        asks = price.get("asks", [])
        if not bids or not asks:
            raise BrokerError(f"OANDA returned an incomplete price for {instrument}")
        quote = Quote(
            instrument=instrument,
            time=str(price["time"]),
            bid=float(bids[0]["price"]),
            ask=float(asks[0]["price"]),
            tradeable=bool(price.get("tradeable", False)),
        )
        log_event(
            LOGGER,
            logging.INFO,
            "market.quote.received",
            broker=self.name,
            instrument=instrument,
            quote_time=quote.time,
            bid=quote.bid,
            ask=quote.ask,
            spread=quote.ask - quote.bid,
            tradeable=quote.tradeable,
        )
        return quote

    def get_pricing_context(self, instruments: Sequence[str]) -> Mapping[str, Any]:
        """Return prices and non-deprecated account-home conversion factors."""

        names = [str(item).strip() for item in instruments if str(item).strip()]
        if not names:
            raise ValueError("at least one instrument is required")
        response = self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/pricing",
            query={
                "instruments": ",".join(names),
                "includeHomeConversions": "true",
                "includeUnitsAvailable": "false",
            },
        )
        if not isinstance(response.get("prices"), list):
            raise BrokerError("OANDA pricing context is missing prices")
        if not isinstance(response.get("homeConversions"), list):
            raise BrokerError("OANDA pricing context is missing home conversions")
        return response

    def get_authorized_accounts(self) -> list[Mapping[str, Any]]:
        """Return v20 accounts visible to the current personal access token."""

        response = self._request("GET", "/accounts")
        accounts = response.get("accounts")
        if not isinstance(accounts, list) or any(
            not isinstance(item, Mapping) or not item.get("id") for item in accounts
        ):
            raise BrokerError("OANDA authorized-account response is invalid")
        return list(accounts)

    def get_account_summary(self) -> Mapping[str, Any]:
        response = self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/summary",
        )
        account = response.get("account")
        if not isinstance(account, dict):
            raise BrokerError("OANDA account summary is missing")
        return account

    def get_account_instruments(
        self, instruments: Sequence[str]
    ) -> list[Mapping[str, Any]]:
        """Return account-specific instrument metadata such as financing rates."""

        names = [str(item).strip() for item in instruments if str(item).strip()]
        if not names:
            raise ValueError("at least one instrument is required")
        response = self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/instruments",
            query={"instruments": ",".join(names)},
        )
        items = response.get("instruments")
        if not isinstance(items, list):
            raise BrokerError("OANDA account instrument metadata is missing")
        by_name = {
            str(item.get("name")): item
            for item in items
            if isinstance(item, dict) and item.get("name")
        }
        missing = [name for name in names if name not in by_name]
        if missing:
            raise BrokerError(
                f"OANDA instrument metadata missing for {','.join(missing)}"
            )
        return [by_name[name] for name in names]

    def get_transactions_since(self, transaction_id: str) -> Mapping[str, Any]:
        """Return account transactions created after ``transaction_id``."""

        if not transaction_id:
            raise ValueError("transaction_id is required")
        return self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/transactions/sinceid",
            query={"id": transaction_id},
        )

    def get_order(self, client_order_id: str) -> Mapping[str, Any] | None:
        try:
            response = self._request(
                "GET",
                f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/orders/"
                f"@{urllib.parse.quote(client_order_id, safe='-_')}",
            )
        except BrokerError as exc:
            if "HTTP 404" in str(exc):
                return None
            raise
        order = response.get("order")
        return order if isinstance(order, dict) else None

    def get_open_trades(self) -> list[Mapping[str, Any]]:
        response = self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/openTrades",
        )
        trades = response.get("trades", [])
        if not isinstance(trades, list):
            raise BrokerError("OANDA openTrades response is invalid")
        return [trade for trade in trades if isinstance(trade, dict)]

    def get_transaction(self, transaction_id: str) -> Mapping[str, Any]:
        response = self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/transactions/"
            f"{urllib.parse.quote(str(transaction_id), safe='')}",
        )
        transaction = response.get("transaction")
        if not isinstance(transaction, dict):
            raise BrokerError("OANDA transaction response is invalid")
        return transaction

    def get_closed_trades(self, count: int = 50) -> list[Mapping[str, Any]]:
        """Most recently closed trades, newest first."""

        if count < 1 or count > 500:
            raise ValueError("closed-trade count must be between 1 and 500")
        response = self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/trades",
            query={"state": "CLOSED", "count": count},
        )
        trades = response.get("trades", [])
        if not isinstance(trades, list):
            raise BrokerError("OANDA trades response is invalid")
        return [trade for trade in trades if isinstance(trade, dict)]

    def get_pending_orders(self) -> list[Mapping[str, Any]]:
        response = self._request(
            "GET",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/pendingOrders",
        )
        orders = response.get("orders", [])
        if not isinstance(orders, list):
            raise BrokerError("OANDA pendingOrders response is invalid")
        return [order for order in orders if isinstance(order, dict)]

    def replace_trade_orders(
        self,
        trade_id: str,
        stop_loss: float,
        take_profit: float | None,
    ) -> Mapping[str, Any]:
        self._require_order_submission()
        if not trade_id or stop_loss <= 0:
            raise ValueError("trade_id and a positive stop loss are required")
        payload: dict[str, Any] = {
            "stopLoss": {
                "timeInForce": "GTC",
                "price": self._format_price(stop_loss),
            },
            "takeProfit": None,
        }
        if take_profit is not None:
            if take_profit <= 0:
                raise ValueError("take profit must be positive")
            payload["takeProfit"] = {
                "timeInForce": "GTC",
                "price": self._format_price(take_profit),
            }
        return self._request(
            "PUT",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/trades/"
            f"{urllib.parse.quote(str(trade_id), safe='-_')}/orders",
            payload=payload,
        )

    def close_trade(self, trade_id: str) -> Mapping[str, Any]:
        self._require_order_submission()
        if not trade_id:
            raise ValueError("trade_id is required")
        return self._request(
            "PUT",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/trades/"
            f"{urllib.parse.quote(str(trade_id), safe='-_')}/close",
            payload={"units": "ALL"},
        )

    def set_trade_client_extensions(
        self,
        trade_id: str,
        *,
        client_id: str,
        tag: str,
        comment: str,
    ) -> Mapping[str, Any]:
        """Backfill identity on an already-open trade that has none.

        Needed for trades opened before ``tradeClientExtensions`` was added to
        ``submit_order``; exit management cannot find an untagged trade.
        """

        self._require_order_submission()
        if not trade_id:
            raise ValueError("trade_id is required")
        return self._request(
            "PUT",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/trades/"
            f"{urllib.parse.quote(str(trade_id), safe='-_')}/clientExtensions",
            payload={
                "clientExtensions": {
                    "id": client_id,
                    "tag": tag,
                    "comment": comment,
                }
            },
        )

    def cancel_order(self, order_id: str) -> Mapping[str, Any]:
        """Cancel one pending order by broker order ID."""

        self._require_order_submission()
        if not order_id:
            raise ValueError("order_id is required")
        return self._request(
            "PUT",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/orders/"
            f"{urllib.parse.quote(str(order_id), safe='-_')}/cancel",
        )

    def submit_order(self, intent: OrderIntent) -> ExecutionResult:
        if not self.config.allow_order_submission:
            log_event(
                LOGGER,
                logging.WARNING,
                "order.submission.blocked",
                broker=self.name,
                strategy_id=intent.strategy_id,
                client_order_id=intent.client_order_id,
                reason="order_submission_disabled",
            )
            raise OrderSubmissionDisabled(
                "OANDA order submission is disabled; set QB_ENABLE_ORDER_SUBMISSION=true explicitly"
            )

        signed_units = intent.units if intent.side is OrderSide.BUY else -intent.units
        client_extensions = {
            "id": intent.client_order_id,
            "tag": intent.strategy_id,
            "comment": self._client_comment(intent),
        }
        order: dict[str, Any] = {
            "type": intent.order_type.value,
            "instrument": intent.instrument,
            "units": self._format_units(signed_units),
            "timeInForce": "FOK" if intent.order_type is OrderType.MARKET else "GTD",
            "positionFill": "DEFAULT",
            "stopLossOnFill": {"price": self._format_price(intent.stop_loss)},
            "clientExtensions": client_extensions,
            # OANDA does not copy an order's clientExtensions onto the trade it
            # opens; tradeClientExtensions must be set explicitly or the filled
            # trade carries no identity and exit management can never find it.
            "tradeClientExtensions": {
                "id": f"{intent.client_order_id}-trade",
                "tag": intent.strategy_id,
                "comment": self._client_comment(intent),
            },
        }
        if intent.order_type is OrderType.LIMIT:
            order["price"] = self._format_price(float(intent.price))
            order["gtdTime"] = intent.gtd_time
        if intent.take_profit is not None:
            order["takeProfitOnFill"] = {
                "price": self._format_price(intent.take_profit)
            }
        response = self._request(
            "POST",
            f"/accounts/{urllib.parse.quote(self.config.account_id, safe='-')}/orders",
            payload={"order": order},
        )
        created = response.get("orderCreateTransaction", {})
        filled = response.get("orderFillTransaction", {})
        order_id = str(created.get("id")) if created.get("id") is not None else None
        accepted = bool(order_id) and "orderCancelTransaction" not in response
        message = "filled" if filled else ("accepted" if accepted else "rejected")
        log_event(
            LOGGER,
            logging.INFO if accepted else logging.WARNING,
            "order.submission.completed",
            broker=self.name,
            strategy_id=intent.strategy_id,
            client_order_id=intent.client_order_id,
            broker_order_id=order_id,
            instrument=intent.instrument,
            side=intent.side.value,
            units=intent.units,
            stop_loss=intent.stop_loss,
            take_profit=intent.take_profit,
            accepted=accepted,
            fill_transaction_id=filled.get("id"),
            cancel_transaction_id=response.get("orderCancelTransaction", {}).get("id"),
        )
        return ExecutionResult(
            accepted=accepted,
            broker=self.name,
            broker_order_id=order_id,
            message=message,
            raw=response,
        )

    def _require_order_submission(self) -> None:
        if not self.config.allow_order_submission:
            raise OrderSubmissionDisabled(
                "OANDA order mutation is disabled; set QB_ENABLE_ORDER_SUBMISSION=true explicitly"
            )

    @staticmethod
    def _client_comment(intent: OrderIntent) -> str:
        magic = intent.metadata.get("legacy_magic")
        profile = intent.metadata.get("profile")
        slot = intent.metadata.get("slot")
        parent_trade_id = intent.metadata.get("parent_trade_id")
        parts = ["QuantBrain"]
        if magic is not None:
            parts.append(f"m={magic}")
        if profile is not None:
            parts.append(f"p={profile}")
        if slot is not None and int(slot) != 1:
            parts.append(f"s={int(slot)}")
        if parent_trade_id:
            parts.append(f"parent={parent_trade_id}")
        return "|".join(parts)[:128]

    @staticmethod
    def _format_units(units: float) -> str:
        return str(int(units)) if float(units).is_integer() else format(units, ".8f").rstrip("0")

    @staticmethod
    def _format_price(price: float) -> str:
        return format(price, ".10f").rstrip("0").rstrip(".")
