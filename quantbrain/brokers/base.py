"""Interfaces implemented by direct broker adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Mapping, Sequence

from quantbrain.domain import Candle, ExecutionResult, OrderIntent, Quote


class BrokerError(RuntimeError):
    """A broker request failed or returned an invalid response."""


class OrderSubmissionDisabled(BrokerError):
    """Live/practice order submission was not explicitly enabled."""


class BrokerAdapter(ABC):
    name: str

    @abstractmethod
    def get_candles(
        self,
        instrument: str,
        granularity: str,
        count: int,
        price: str = "M",
    ) -> Sequence[Candle]:
        raise NotImplementedError

    @abstractmethod
    def get_quote(self, instrument: str) -> Quote:
        raise NotImplementedError

    @abstractmethod
    def get_account_summary(self) -> Mapping[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def submit_order(self, intent: OrderIntent) -> ExecutionResult:
        raise NotImplementedError
